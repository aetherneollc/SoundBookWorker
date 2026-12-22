extends Node2D

const MASTER := 320
const FONT_SIZE := 12
const INK_ABOVE := 10
const LINE_STEP := 14
const RoadArt = preload("res://road_art.gd")
const EnvironmentFX = preload("res://environment_fx.gd")
const JuiceFX = preload("res://juice_fx.gd")
const IsoBattlefield = preload("res://iso_battlefield.gd")

var aspect := "landscape"
var view_w := 320
var view_h := 180
var total_frames := 1
var frame := -1
var loaded := false
var stage: Dictionary = {}
var stage_dir := ""
var library := ""
var font: FontFile
var master: Image
var world_tex: ImageTexture
var scenes := {}
var characters := {}
var props := {}
var vehicles := {}
var traffic_sprites := {}
var iso_units := {}
var tint_cache := {}
var _wound_cache := {}
var _gore_cache := {}
var prop_centers := {}
var explosion_sheet: Image = null
var explosion_loaded := false
var closeups := {}
var _drive_fpv = null
var output_mode := "production"
var render_mode := "pixel"
var draw_scale := 1
var logical_w := 320
var logical_h := 180
var integer_scale := true
var fixed_palette := false
var hard_outline := false
var black_stroke := false
var anchor_log := false
var anchor_frame := 0
var hi_character_dir := ""
var profile_hi_character_map := {}
var stage_hi_character_map := {}
var hand_hi_name := "wheel_hands_rot_sheet_hi.png"
var profile_hi_bg := ""
var profile_hi_bg_skip := false
var profile_hi_prop_dir := ""
var profile_hi_prop_overrides := {}
var stage_hi_bg := ""
var stage_hi_bg_skip_set := false
var stage_hi_bg_skip := false
var stage_hi_prop_dir := ""
var stage_hi_prop_overrides := {}
var _hi_figure_cache := {}
var _hi_bg_cache := {}
var _hi_prop_meta_cache := {}
var _hi_prop_index := {}
var _hi_prop_index_ready := false
var _actor_manifest_cache := {}
var _hi_frame_cache := {}
var _door_cover := {}
var _hands_hi_reported := false
var _anchors_printed := false
var _native_plate = null
var _forward_plate_cache: Image = null
var _forward_plate_key := ""
var _cockpit_meta_cache := {}
var _cockpit_meta_ready := false
var _cutout_cache := {}
var _shadow_stamp := {}
var sprite_ops: Array = []
var shadow_ops: Array = []
var actor_ops: Array = []
var _logging_actor := false
var _flash_cache := {}
var _sprite_cache := {}
var _static_canvas: Image = null
var _static_key := ""
var paint_scene_id := ""
var paint_scene_animates := true
var weapon_kinds: Dictionary = {}
var weapon_match: Array = []
var weapon_named: Dictionary = {}
var weapon_fallback := "sword"
var _weapon_regex: Array = []
var _weapon_cache: Dictionary = {}
var _weapons_ready := false
var _held_log: FileAccess = null
var _held_records: Array = []
var _held_span_start := 0
var _held_span_end := 0
var _held_log_reported := false

func _drive_fx():
	if _drive_fpv == null:
		_drive_fpv = load("res://drive_fpv.gd")
	return _drive_fpv

func _ready() -> void:
	var args := OS.get_cmdline_user_args()
	aspect = "portrait" if args.size() >= 1 and str(args[0]) == "portrait" else "landscape"
	if aspect == "portrait":
		view_w = 180
		view_h = 320
	else:
		view_w = 320
		view_h = 180
	logical_w = view_w
	logical_h = view_h
	_load_render_profile()
	view_w = logical_w * draw_scale
	view_h = logical_h * draw_scale
	var stage_path := "res://stage.json"
	if FileAccess.file_exists("res://runtime.txt"):
		stage_path = FileAccess.get_file_as_string("res://runtime.txt").strip_edges()
	elif args.size() >= 2:
		stage_path = str(args[1])
	stage_path = stage_path.replace("\\", "/")
	var stage_os := stage_path
	if stage_os.begins_with("res://"):
		stage_os = ProjectSettings.globalize_path(stage_os).replace("\\", "/")
	stage_dir = stage_os.get_base_dir()
	var text := FileAccess.get_file_as_string(stage_os if not stage_path.begins_with("res://") else stage_path)
	if text.begins_with("\uFEFF"):
		text = text.substr(1)
	var parsed = JSON.parse_string(text)
	if parsed == null or not (parsed is Dictionary):
		print("SCRIPT ERROR: unreadable stage " + stage_path)
		return
	stage = parsed
	total_frames = maxi(1, int(stage.get("total_frames", 1)))
	output_mode = str(stage.get("output_mode", "production"))
	if args.size() >= 4:
		var requested := str(args[3]).strip_edges()
		if requested == "production" or requested == "demo" or requested == "debug":
			output_mode = requested
	_held_span_start = 0
	_held_span_end = total_frames
	if args.size() >= 3:
		var requested_frame := clampi(int(args[2]), 0, total_frames - 1)
		frame = requested_frame - 1
		_held_span_start = requested_frame
	_held_span_end = _span_end(_held_span_start)
	library = stage_dir.path_join(str(stage.get("library", "pixel_library"))).replace("\\", "/")
	_load_weapons()
	_load_font(library.path_join("fonts/default.ttf").replace("\\", "/"))
	master = Image.create_empty(MASTER, MASTER, false, Image.FORMAT_RGBA8)
	texture_filter = TEXTURE_FILTER_NEAREST if integer_scale or draw_scale == 1 else TEXTURE_FILTER_LINEAR
	texture_repeat = TEXTURE_REPEAT_DISABLED
	_load_stage_hi_fields()
	loaded = true
	print("pixel-v2 ", aspect, " ", view_w, "x", view_h, " logical ", logical_w, "x", logical_h, " scale ", draw_scale, " frames ", total_frames, " mode ", output_mode, " render ", render_mode)

func _process(_delta: float) -> void:
	if not loaded:
		return
	if DisplayServer.get_name() != "headless" and not DisplayServer.window_can_draw():
		# A minimised window draws nothing, yet the movie writer goes on saving the last picture
		# drawn as every following frame: the film stands still for the rest of the shot. Say so
		# (the renderer then runs these frames again) and put the window back.
		print("PIXEL-V2 NOT DRAWN ", frame + 1)
		DisplayServer.window_set_mode(DisplayServer.WINDOW_MODE_WINDOWED)
	frame = mini(frame + 1, total_frames - 1)
	queue_redraw()

func _exit_tree() -> void:
	_flush_held_records()
	if _held_log != null:
		_held_log.flush()
		_held_log.close()
		_held_log = null

const Settlement = preload("res://settlement.gd")
var town_assets := {}

const INSERTS := {
	"radio": preload("res://radio_insert.gd"),
	"route": preload("res://route_insert.gd"),
	"clinic": preload("res://clinic_insert.gd"),
}

func _draw_insert(shot: Dictionary) -> bool:
	if aspect != "landscape" or not shot.has("insert"):
		return false
	var spec: Dictionary = shot.insert
	var painter = INSERTS.get(str(spec.get("kind", "")))
	if painter == null and spec.kind != "road":
		return false
	var local_frame := frame - int(shot.start_frame)
	var first := int(spec.get("first", 0))
	var last := int(spec.get("last", int(shot.end_frame)-int(shot.start_frame)))
	if local_frame < first or local_frame >= last:
		return false
	if spec.kind == "road":
		var drive: Dictionary = spec.drive
		var vehicle := _prepare_vehicle(str(drive.vehicle_id))
		_drive_fx().paint(master,drive,local_frame-first+int(spec.offset),aspect,vehicle,_prepare_traffic())
	else:
		painter.paint(master, local_frame-first, last-first, spec)
	var plate := master.get_region(Rect2i(0,120,320,180))
	if draw_scale != 1:
		plate.resize(view_w, view_h, Image.INTERPOLATE_NEAREST)
	if world_tex == null:
		world_tex = ImageTexture.create_from_image(plate)
	else:
		world_tex.set_image(plate)
	draw_texture(world_tex, Vector2.ZERO)
	_paint_cards(shot,frame)
	return true


func _draw() -> void:
	if not loaded or frame < 0:
		return
	_held_records.clear()
	_native_plate = null
	sprite_ops.clear()
	shadow_ops.clear()
	actor_ops.clear()
	_door_cover.clear()
	var shot := _shot_for(frame)
	if _draw_insert(shot):
		return
	var anim_frame := JuiceFX.effective_frame(shot, frame)
	var actors := _actor_samples(shot, anim_frame)
	var prop_items := _prop_runtime(shot, anim_frame)
	var states := _scene_runtime(shot, frame)
	var scene: Dictionary = _prepare_scene(str(shot.get("scene_id", "")))
	prop_centers.clear()
	var cam := _camera(shot, actors)
	_paint_world(scene, states, actors, prop_items, cam, anim_frame, shot)
	cam = _camera(shot, actors)
	var struck := JuiceFX.impact_frame_local(shot, frame)
	if struck >= 0:
		_paint_impact_frame(cam, struck)
	_paint_effects(scene, shot, frame, cam)
	if draw_scale == 1:
		EnvironmentFX.foreground(master, shot, frame)
	var shake := JuiceFX.compute_shake(shot, frame)
	_present(cam, shake)
	_paint_closeup_plate(shot)
	_paint_cards(shot, frame)
	if output_mode == "debug":
		_paint_debug_hud(shot, actors, cam)
	_flush_held_records()

func _load_font(path: String) -> void:
	font = FontFile.new()
	var err := font.load_dynamic_font(path)
	font.antialiasing = TextServer.FONT_ANTIALIASING_NONE
	font.subpixel_positioning = TextServer.SUBPIXEL_POSITIONING_DISABLED
	font.hinting = TextServer.HINTING_NONE
	font.oversampling = 1.0
	font.generate_mipmaps = false
	font.multichannel_signed_distance_field = false
	if err != OK:
		print("SCRIPT ERROR: cannot load font " + path)
		font = null

func _load_image(path: String, required: bool) -> Image:
	var img := Image.load_from_file(path)
	if img == null or img.is_empty():
		var message := "Cannot load image " + path
		push_error(message)
		if required:
			print("SCRIPT ERROR: " + message)
		img = Image.create_empty(1, 1, false, Image.FORMAT_RGBA8)
		img.fill(Color8(255, 0, 255, 255))
		return img
	if img.get_format() != Image.FORMAT_RGBA8:
		img.convert(Image.FORMAT_RGBA8)
	return img

func _read_json(path: String) -> Dictionary:
	var text := FileAccess.get_file_as_string(path)
	if text.begins_with("\uFEFF"):
		text = text.substr(1)
	var parsed = JSON.parse_string(text)
	if parsed is Dictionary:
		return parsed
	print("SCRIPT ERROR: bad json " + path)
	return {}

func _shot_for(index: int) -> Dictionary:
	var shots: Array = stage.get("shots", [])
	for shot in shots:
		if index >= int(shot.start_frame) and index < int(shot.end_frame):
			return shot
	if shots.is_empty():
		return {}
	return shots[shots.size() - 1]

func _actor_samples(shot: Dictionary, index: int) -> Dictionary:
	var samples := {}
	for actor in shot.get("actors", []):
		samples[str(actor.id)] = _sample_track(actor, index)
	return samples

func _combat_progress(t: float, action: String, distance: float, facing: int, trail: int) -> float:
	# Preserve authored end points, holds and the linear gait of walking sheets.
	# A reaction travels fastest immediately after contact, then loses momentum.
	if action in ["hit", "die", "dodge_back"] or (action == "parry" and distance * facing < 0.0):
		return t * (2.0 - t)
	if action == "slash" and trail > 0 and distance * facing > 0.0:
		return t * t * (3.0 - 2.0 * t)
	return t

func _sample_track(actor: Dictionary, index: int) -> Dictionary:
	var tracks: Array = actor.get("tracks", [])
	var track: Dictionary = tracks[0] if not tracks.is_empty() else {}
	for candidate in tracks:
		var t0 := int(candidate.start_frame)
		var t1 := int(candidate.end_frame)
		track = candidate
		if index >= t0 and index < t1:
			break
	var start := int(track.get("start_frame", 0))
	var end := int(track.get("end_frame", start + 1))
	var span := end - start
	var t := 0.0
	if span <= 1:
		t = 1.0 if index > start else 0.0
	else:
		t = clampf(float(index - start) / float(span - 1), 0.0, 1.0)
	var origin: Array = track.get("from", [0, 0])
	var dest: Array = track.get("to", origin)
	var action := str(track.get("action", "idle"))
	var facing := int(track.get("facing", 1))
	var ghosts := int(track.get("ghost", 0))
	var dx := float(dest[0]) - float(origin[0])
	var previous := maxf(0.0, t - 1.0 / float(maxi(1, span - 1)))
	var progress := _combat_progress(t, action, dx, facing, ghosts)
	var last_progress := _combat_progress(previous, action, dx, facing, ghosts)
	return {
		"x": roundi(lerpf(float(origin[0]), float(dest[0]), progress)),
		"y": roundi(lerpf(float(origin[1]), float(dest[1]), t)),
		"action": action,
		"facing": facing,
		"dir": str(track.get("dir", "front")),
		"start": start,
		"end": end,
		"scale": _scale_of(track, actor),
		# Film frames the animation is already into when the track starts, so a pose reached in
		# the previous shot (a body on the ground) is held instead of being played again.
		"anim_offset": maxi(0, int(track.get("anim_offset", 0))),
		# rate: the animation plays this many times faster (a hurried walk, a limp); 0 holds the
		#   frame the track starts on (anim_offset) for the whole track: a blow held as it lands.
		# hop: pixels the feet leave the ground at the top of a leap over the track.
		# wounds: where the body has been hit ("arm", "chest", "leg"...), shown as blood on it.
		# gore: the body is cut apart on this track, see _draw_gore.
		# ghost: how many after-images trail a figure that moves fast (a lunge, a dash).
		"rate": clampf(float(track.get("rate", 1.0)), 0.0, 4.0),
		"hop": int(track.get("hop", 0)),
		"wounds": track.get("wounds", []),
		"gore": track.get("gore", {}),
		"ghost": ghosts,
		"vx": dx * (progress - last_progress),
		"travelled": absf(dx * progress),
	}

func _prop_runtime(shot: Dictionary, index: int) -> Array:
	var items: Array = []
	for raw in shot.get("props", []):
		var holder := ""
		if raw.has("holder") and raw.holder != null:
			holder = str(raw.holder)
		var at = null
		if raw.has("at") and raw.at is Array:
			at = raw.at
		var show_frame := -1
		if raw.has("show_at") and raw.get("show_at") != null:
			show_frame = int(shot.get("start_frame", 0)) + int(raw.get("show_at"))
		items.append({
			"id": str(raw.id),
			"holder": holder,
			"at": at,
			"mounted": bool(raw.get("mount", false)),
			"state": str(raw.get("state", "default")),
			"state_frame": int(shot.get("start_frame", 0)),
			"pocket": bool(raw.get("pocket", false)),
			"airborne": bool(raw.get("airborne", false)),
			"ephemeral": bool(raw.get("ephemeral", false)),
			"show_frame": show_frame,
			"hidden": false,
		})
	for ev in shot.get("events", []):
		if int(ev.frame) > index:
			break
		var item = _find_prop(items, str(ev.get("prop", "")))
		match str(ev.op):
			"prop_give":
				if item != null:
					item.holder = str(ev.get("to", ""))
					item.at = null
			"prop_take":
				if item != null:
					item.holder = str(ev.get("actor", ""))
					item.at = null
			"prop_place":
				if item != null:
					item.holder = ""
					item.mounted = false
					item.pocket = false
					item.at = ev.get("at", item.at)
					if bool(ev.get("airborne", false)):
						item.airborne = true
			"vehicle_mount":
				if item != null:
					var park = ev.get("at", item.at)
					if park is Array and park.size() >= 2:
						item["park_at"] = [int(park[0]), int(park[1])]
					item.holder = str(ev.get("actor", ""))
					item.at = null
					item.mounted = true
			"vehicle_dismount":
				if item != null:
					item.mounted = false
					item.holder = ""
					var drop_at = ev.get("at", item.get("park_at", item.at))
					item.at = drop_at
			"prop_state":
				if item != null:
					item.state = str(ev.get("state", item.state))
					item.state_frame = int(ev.frame)
			"prop_move":
				# Events run in frame order, so item.at is still the start point here.
				if item != null and item.at is Array and ev.get("to") is Array:
					var dest: Array = ev.to
					var span := maxi(1, int(ev.get("frames", 1)))
					var curve := str(ev.get("ease", "linear"))
					var u := _eased(clampf(float(index - int(ev.frame) + 1) / float(span), 0.0, 1.0), curve)
					var u_before := _eased(clampf(float(index - int(ev.frame)) / float(span), 0.0, 1.0), curve)
					# How far the prop has come along the ground in this shot and how fast it is going
					# now: a rolling state draws its wheels by the distance, not by the clock.
					var run := float(dest[0]) - float(item.at[0])
					item["rolled"] = float(item.get("rolled", 0.0)) + run * u
					item["vx"] = run * (u - u_before)
					item.at = [
						roundi(lerpf(float(item.at[0]), float(dest[0]), u)),
						roundi(lerpf(float(item.at[1]), float(dest[1]), u)),
					]
					# A thrown talisman is spent on the frame it arrives. The burst takes that spot.
					if bool(ev.get("consume", false)) and index >= int(ev.frame) + span:
						item.hidden = true
						item.at = null
						item.holder = ""
	return items

func _eased(u: float, curve: String) -> float:
	match curve:
		"in":
			return u * u
		"out":
			return 1.0 - (1.0 - u) * (1.0 - u)
		"inout":
			return u * u * (3.0 - 2.0 * u)
	return u

func _find_prop(items: Array, id: String):
	for item in items:
		if str(item.id) == id:
			return item
	return null

func _scene_runtime(shot: Dictionary, index: int) -> Dictionary:
	var states := {}
	for key in shot.get("scene_state", {}):
		states[str(key)] = str(shot.scene_state[key])
	for ev in shot.get("events", []):
		if int(ev.frame) > index:
			break
		if str(ev.op) == "scene_state":
			states[str(ev.get("target", ""))] = str(ev.get("state", ""))
	return states

func _prepare_scene(scene_id: String) -> Dictionary:
	if scenes.has(scene_id):
		return scenes[scene_id]
	var folder := library.path_join("scenes").path_join(scene_id).replace("\\", "/")
	var data := _read_json(folder.path_join("scene.json"))
	var bg := _load_image(folder.path_join("bg.png"), true)
	var fg: Image = null
	var fg_path := folder.path_join("fg.png")
	if FileAccess.file_exists(fg_path):
		fg = _load_image(fg_path, false)
	var occluders: Array = []
	for raw in data.get("occluders", []):
		var file := folder.path_join(str(raw.get("file", ""))).replace("\\", "/")
		var pos: Array = raw.get("pos", [0, 0])
		occluders.append({
			"image": _load_image(file, true),
			"x": int(pos[0]),
			"y": int(pos[1]),
			"base_y": int(raw.get("base_y", 0)),
		})
	var layers := {}
	for target in data.get("states", {}):
		var values: Dictionary = data.states[target].get("values", {})
		var stored := {}
		for name in values:
			var layer = values[name]
			if layer == null:
				stored[str(name)] = null
				continue
			var pos: Array = layer.get("pos", [0, 0]) if layer.has("pos") and layer.pos is Array else [0, 0]
			stored[str(name)] = {
				"image": _load_image(folder.path_join(str(layer.get("file", ""))), true),
				"x": int(pos[0]),
				"y": int(pos[1]),
			}
		layers[str(target)] = stored
	var parallax: Array = []
	for p_raw in data.get("parallax_layers", []):
		if p_raw is Dictionary and p_raw.has("file"):
			parallax.append({
				"image": _load_image(folder.path_join(str(p_raw.file)).replace("\\", "/"), true),
				"factor": float(p_raw.get("factor", 1.0)),
				"y": int(p_raw.get("y", 0)),
			})
	var packed := {
		"data": data,
		"bg": bg,
		"fg": fg,
		"parallax": parallax,
		"occluders": occluders,
		"layers": layers,
		"master_size": _scene_master_size(data, bg),
		"shadow": _parse_color(str(data.get("light", {}).get("shadow", "#00000066")), Color8(0, 0, 0, 102)),
		"tint": _parse_color(str(data.get("light", {}).get("actor_tint", "#ffffff")), Color8(255, 255, 255, 255)),
	}
	scenes[scene_id] = packed
	return packed

func _slice_action_sheet(sheet: Image, actions: Dictionary, cell: Vector2i) -> Dictionary:
	var frames := {}
	for action_name in actions:
		var spec: Dictionary = actions[action_name]
		var directions: Dictionary = spec.get("directions", {})
		var by_dir := {}
		for dir_name in ["front", "side", "back"]:
			var row := int(spec.get("row", 0))
			if directions.has(dir_name) and directions[dir_name] is Dictionary:
				row = int(directions[dir_name].get("row", row))
			var count := maxi(1, int(spec.get("frames", 1)))
			var cells: Array = []
			for col in count:
				var base := _cell(sheet, Rect2i(col * cell.x, row * cell.y, cell.x, cell.y))
				var flipped := base.duplicate()
				flipped.flip_x()
				cells.append({"image": base, "flip": flipped})
			by_dir[dir_name] = cells
		frames[str(action_name)] = by_dir
	return frames


func _variant_prop_ids(data: Dictionary, folder: String) -> Array:
	var ids: Array = []
	var seen := {}
	var listed = data.get("variants", [])
	if listed is Array:
		for entry in listed:
			var name := str(entry)
			if name != "" and not seen.has(name):
				ids.append(name)
				seen[name] = true
	var vdir := DirAccess.open(folder.path_join("variants"))
	if vdir != null:
		for fname in vdir.get_files():
			var file_name := str(fname)
			if not file_name.ends_with(".png"):
				continue
			var name := file_name.trim_suffix(".png")
			if name != "" and not seen.has(name):
				ids.append(name)
				seen[name] = true
	return ids


func _prepare_character(char_id: String) -> Dictionary:
	if characters.has(char_id):
		return characters[char_id]
	var folder := library.path_join("characters").path_join(char_id).replace("\\", "/")
	var data := _read_json(folder.path_join("character.json"))
	var sheet := _load_image(folder.path_join("sheet.png"), true)
	var cell := Vector2i(int(data.get("cell", [48, 64])[0]), int(data.get("cell", [48, 64])[1]))
	var foot_raw: Array = data.get("foot", [cell.x >> 1, cell.y - 4])
	var foot := Vector2i(int(foot_raw[0]), int(foot_raw[1]))
	var actions: Dictionary = data.get("actions", {})
	var frames := _slice_action_sheet(sheet, actions, cell)
	var variant_frames := {}
	var variants_dir := folder.path_join("variants")
	for variant_prop_id in _variant_prop_ids(data, folder):
		var vpath := variants_dir.path_join(str(variant_prop_id) + ".png")
		if not FileAccess.file_exists(vpath):
			continue
		var vsheet := _load_image(vpath, true)
		variant_frames[str(variant_prop_id)] = _slice_action_sheet(vsheet, actions, cell)
	var natural_weapons: Array = []
	var raw_natural = data.get("natural_weapons", [])
	if raw_natural is Array:
		for entry in raw_natural:
			var natural_name := str(entry)
			if natural_name != "":
				natural_weapons.append(natural_name)
	var variant_actions: Dictionary = {}
	var raw_variant_actions = data.get("variant_actions", {})
	if raw_variant_actions is Dictionary:
		variant_actions = raw_variant_actions
	var grip_anchors: Dictionary = {}
	var raw_grip_anchors = data.get("grip_anchors", {})
	if raw_grip_anchors is Dictionary:
		grip_anchors = raw_grip_anchors
	var schema_version := int(data.get("schema_version", 1))
	var packed := {
		"id": char_id,
		"cell": cell,
		"foot": foot,
		"shadow_w": int(data.get("shadow_w", 20)),
		"height_px": int(data.get("height_px", int(foot_raw[1]))),
		"actions": actions,
		"frames": frames,
		"variant_frames": variant_frames,
		"carry_actions": data.get("carry_actions", {}),
		"natural_weapons": natural_weapons,
		"variant_actions": variant_actions,
		"grip_anchors": grip_anchors,
		"schema_version": schema_version,
	}
	if render_mode == "pixel":
		preload("res://combat_pose.gd").prepare(packed, data)
	characters[char_id] = packed
	return packed

func _prepare_prop(prop_id: String) -> Dictionary:
	if props.has(prop_id):
		return props[prop_id]
	var folder := library.path_join("props").path_join(prop_id).replace("\\", "/")
	var data := _read_json(folder.path_join("prop.json"))
	var sheet := _load_image(folder.path_join("sheet.png"), true)
	var cell_raw: Array = data.get("cell", [16, 16])
	var cell := Vector2i(int(cell_raw[0]), int(cell_raw[1]))
	var foot_raw: Array = data.get("foot", [cell.x >> 1, cell.y - 1])
	var foot := Vector2i(int(foot_raw[0]), int(foot_raw[1]))
	var states: Dictionary = data.get("states", {})
	var frames := {}
	for state_name in states:
		var spec: Dictionary = states[state_name]
		var row := int(spec.get("row", 0))
		var count := maxi(1, int(spec.get("frames", 1)))
		var cells: Array = []
		for col in count:
			cells.append(_cell(sheet, Rect2i(col * cell.x, row * cell.y, cell.x, cell.y)))
		frames[str(state_name)] = cells
	var seat = null
	var raw_seat = data.get("seat", null)
	if raw_seat is Dictionary and raw_seat.has("x") and raw_seat.has("y"):
		seat = Vector2i(int(raw_seat.x), int(raw_seat.y))
	var grip := foot
	var grip_raw = data.get("grip", null)
	if grip_raw is Array and grip_raw.size() >= 2:
		grip = Vector2i(int(grip_raw[0]), int(grip_raw[1]))
	var weapon_meta := {}
	var raw_weapon = data.get("weapon", null)
	if raw_weapon is Dictionary:
		weapon_meta = raw_weapon
	elif raw_weapon is String and str(raw_weapon) != "":
		weapon_meta = {"kind": str(raw_weapon)}
	var packed := {
		"id": prop_id,
		"cell": cell,
		"foot": foot,
		"grip_class": str(data.get("grip_class", "")),
		"grip": grip,
		"hold_max_px": int(data.get("hold_max_px", 0)),
		"weapon_meta": weapon_meta,
		"seat": seat,
		"seat_space": str(data.get("seat_space", "")),
		"shadow_w": int(data.get("shadow_w", 0)),
		"role": str(data.get("role", "")),
		"ephemeral": bool(data.get("ephemeral", false)) or str(data.get("role", "")) == "effect",
		"states": states,
		"frames": frames,
		"door_handle": _landmark_point(data, "door_handle"),
		"stand_point": _landmark_point(data, "stand_point"),
		"sill": _landmark_point(data, "sill"),
		"door_frame_top": _landmark_point(data, "door_frame_top"),
		"door_hinge": _landmark_point(data, "door_hinge"),
	}
	props[prop_id] = packed
	return packed


func _prepare_vehicle(vehicle_id: String) -> Dictionary:
	if vehicle_id == "":
		return {}
	if vehicles.has(vehicle_id):
		return vehicles[vehicle_id]
	var folder := library.path_join("vehicles").path_join(vehicle_id).replace("\\", "/")
	var meta_path := folder.path_join("vehicle.json")
	if not FileAccess.file_exists(meta_path):
		vehicles[vehicle_id] = {}
		return {}
	var data := _read_json(meta_path)
	var cockpit_path := folder.path_join("cockpit.png")
	var rear_path := folder.path_join("rear.png")
	var rear_sheet_path := folder.path_join("rear_sheet.png")
	var wheel_sheet_path := folder.path_join("wheel_sheet.png")
	var wheel_rot_path := folder.path_join("wheel_rot_sheet.png")
	var hands_rot_path := folder.path_join("hands_rot_sheet.png")
	var wheel_hands_rot_path := folder.path_join("wheel_hands_rot_sheet.png")
	var dial_mask_path := folder.path_join("dial_mask.png")
	var packed := data.duplicate()
	packed["cockpit"] = _load_image(cockpit_path, false) if FileAccess.file_exists(cockpit_path) else null
	packed["rear"] = _load_image(rear_path, false) if FileAccess.file_exists(rear_path) else null
	packed["rear_sheet"] = _load_image(rear_sheet_path, false) if FileAccess.file_exists(rear_sheet_path) else null
	packed["wheel_sheet"] = _load_image(wheel_sheet_path, false) if FileAccess.file_exists(wheel_sheet_path) else null
	packed["wheel_rot_sheet"] = _load_image(wheel_rot_path, false) if FileAccess.file_exists(wheel_rot_path) else null
	packed["hands_rot_sheet"] = _load_image(hands_rot_path, false) if FileAccess.file_exists(hands_rot_path) else null
	packed["wheel_hands_rot_sheet"] = _load_image(wheel_hands_rot_path, false) if FileAccess.file_exists(wheel_hands_rot_path) else null
	packed["dial_mask"] = _load_image(dial_mask_path, false) if FileAccess.file_exists(dial_mask_path) else null
	var hi_hands_path := folder.path_join(hand_hi_name)
	packed["hands_hi_path"] = hi_hands_path
	packed["hands_hi_ready"] = false
	if FileAccess.file_exists(hi_hands_path):
		var hi_img := _load_image(hi_hands_path, false)
		var n_frames := maxi(1, int(data.get("wheel_hands_frames", 5)))
		var frame_w := int(float(hi_img.get_width()) / float(n_frames))
		# The on-disk strip can exceed 320 px only because several small frames sit side by side.
		if frame_w > 320 and hi_img.get_height() > 1:
			packed["hands_hi"] = hi_img
			packed["hands_hi_ready"] = true
			packed["hands_hi_frame_w"] = frame_w
	if render_mode == "realism" and not bool(packed.get("hands_hi_ready", false)) and not _hands_hi_reported:
		_hands_hi_reported = true
		var low: Image = packed.get("wheel_hands_rot_sheet", null)
		var low_w := 0
		var low_h := 0
		if low is Image:
			low_w = low.get_width()
			low_h = low.get_height()
		print("hands-hi missing ", hi_hands_path, " lowres ", low_w, "x", low_h)
	vehicles[vehicle_id] = packed
	return packed


func _prepare_traffic() -> Dictionary:
	if not traffic_sprites.is_empty():
		return traffic_sprites
	for name in ["sedan_rear", "suv_rear", "van_rear", "sedan_front"]:
		var p := library.path_join("vehicles/traffic").path_join(name + ".png").replace("\\", "/")
		if FileAccess.file_exists(p):
			traffic_sprites[name] = _load_image(p, false)
	# Story vehicles a drive shot can put ahead as its lead_car.
	for name in ["wasteland_suv_rear", "raider_moto_rear"]:
		var p := library.path_join("vehicles/chase").path_join(name + ".png").replace("\\", "/")
		if FileAccess.file_exists(p):
			traffic_sprites[name] = _load_image(p, false)
	return traffic_sprites


func _prepare_iso_units() -> Dictionary:
	if not iso_units.is_empty():
		return iso_units
	for kind in ["tank", "humvee"]:
		var p := library.path_join("vehicles/iso_units").path_join(kind + "_sheet.png").replace("\\", "/")
		if FileAccess.file_exists(p):
			var sheet := _load_image(p, false)
			if sheet.get_width() % 6 == 0 and sheet.get_height() < 40:
				var cell_w := int(sheet.get_width() / 6.0)
				sheet.resize(6 * roundi(cell_w * 42.0 / sheet.get_height()), 42, Image.INTERPOLATE_NEAREST)
			iso_units[kind] = sheet
	return iso_units

func _cell(sheet: Image, rect: Rect2i) -> Image:
	var img := Image.create_empty(maxi(1, rect.size.x), maxi(1, rect.size.y), false, Image.FORMAT_RGBA8)
	var width := mini(rect.size.x, sheet.get_width() - rect.position.x)
	var height := mini(rect.size.y, sheet.get_height() - rect.position.y)
	if width > 0 and height > 0 and rect.position.x >= 0 and rect.position.y >= 0:
		img.blit_rect(sheet, Rect2i(rect.position, Vector2i(width, height)), Vector2i.ZERO)
	return img

func _char_id(actor_id: String) -> String:
	var cast: Dictionary = stage.get("cast", {})
	if cast.has(actor_id):
		return str(cast[actor_id].get("char_id", ""))
	return ""

func _prop_id(instance_id: String) -> String:
	var table: Dictionary = stage.get("props", {})
	if table.has(instance_id):
		return str(table[instance_id].get("prop_id", ""))
	return ""

func _scale_of(track: Dictionary, actor: Dictionary) -> int:
	var scale := 0
	if track.get("scale") != null:
		scale = int(track.get("scale"))
	elif actor.get("scale") != null:
		scale = int(actor.get("scale"))
	if scale == 2:
		return 2
	return 1


func _scene_master_size(data: Dictionary, bg: Image) -> Vector2i:
	var size = data.get("size", null)
	if size is Array and size.size() >= 2:
		var w := int(size[0])
		var h := int(size[1])
		if w > 0 and h > 0:
			return Vector2i(w, h)
	return Vector2i(maxi(1, bg.get_width()), maxi(1, bg.get_height()))


func _ensure_master(scene: Dictionary) -> void:
	var size: Vector2i = scene.master_size
	if master.get_width() == size.x and master.get_height() == size.y:
		return
	master = Image.create_empty(size.x, size.y, false, Image.FORMAT_RGBA8)


func _blit_cover(src: Image) -> void:
	var w := mini(src.get_width(), master.get_width())
	var h := mini(src.get_height(), master.get_height())
	if w > 0 and h > 0:
		master.blit_rect(src, Rect2i(0, 0, w, h), Vector2i.ZERO)


func _blend_cover(src: Image) -> void:
	var w := mini(src.get_width(), master.get_width())
	var h := mini(src.get_height(), master.get_height())
	if w > 0 and h > 0:
		master.blend_rect(src, Rect2i(0, 0, w, h), Vector2i.ZERO)


func _load_render_profile() -> void:
	if not FileAccess.file_exists("res://render_profile.json"):
		return
	var data := _read_json("res://render_profile.json")
	render_mode = str(data.get("render_mode", "pixel"))
	draw_scale = maxi(1, int(data.get("draw_scale", 1)))
	integer_scale = bool(data.get("integer_scale", true))
	fixed_palette = bool(data.get("fixed_palette", false))
	hard_outline = bool(data.get("hard_outline", false))
	black_stroke = bool(data.get("black_stroke", false))
	anchor_log = bool(data.get("anchor_log", false))
	anchor_frame = int(data.get("anchor_frame", 0))
	hi_character_dir = str(data.get("hi_character_dir", "")).replace("\\", "/")
	profile_hi_bg = str(data.get("hi_bg_path", "")).replace("\\", "/")
	profile_hi_bg_skip = bool(data.get("hi_bg_skip_occluders", false))
	profile_hi_prop_dir = str(data.get("hi_prop_dir", "")).replace("\\", "/")
	var raw_overrides = data.get("hi_prop_overrides", {})
	profile_hi_prop_overrides = raw_overrides if raw_overrides is Dictionary else {}
	var requested_hand := str(data.get("hand_hi_name", "")).strip_edges()
	if requested_hand != "":
		hand_hi_name = requested_hand
	profile_hi_character_map = _string_map(data.get("hi_character_map", {}))


func _commit_canvas_sprite(image: Image, canvas_pos: Vector2i) -> void:
	if image.get_width() <= 0 or image.get_height() <= 0:
		return
	if draw_scale <= 1:
		master.blend_rect(image, Rect2i(0, 0, image.get_width(), image.get_height()), canvas_pos)
		return
	sprite_ops.append({
		"image": image,
		"x": canvas_pos.x,
		"y": canvas_pos.y,
		"w": image.get_width(),
		"h": image.get_height(),
		"canvas_ready": true,
	})


func _note_door_cover(prop_id: String, veh_x: int, veh_y: int, foot_y: int, body_h: int) -> void:
	var prop := _prepare_prop(prop_id)
	var frame_top = prop.get("door_frame_top", null)
	if not (frame_top is Vector2i) or int(prop.foot.y) <= 0:
		return
	var frame_world_y := veh_y - int(prop.foot.y) + int(frame_top.y)
	var head_y := foot_y - body_h
	if head_y > frame_world_y:
		_door_cover = {"prop_id": prop_id, "x": veh_x, "y": veh_y}


func _cover_door_over_torso(prop: Dictionary, veh_x: int, veh_y: int) -> void:
	var frame_top = prop.get("door_frame_top", null)
	var sill_pt = prop.get("sill", null)
	var handle = prop.get("door_handle", null)
	var hinge = prop.get("door_hinge", null)
	if not (frame_top is Vector2i and sill_pt is Vector2i and handle is Vector2i and hinge is Vector2i):
		return
	var image := _prop_image(prop, "door_open", 0)
	var x0 := mini(handle.x, hinge.x)
	var x1 := maxi(handle.x, hinge.x)
	var y0 := mini(frame_top.y, sill_pt.y)
	var y1 := maxi(frame_top.y, sill_pt.y)
	if x1 - x0 < 2 or y1 - y0 < 2:
		return
	if x0 < 0 or y0 < 0 or x1 > image.get_width() or y1 > image.get_height():
		return
	var slice := image.get_region(Rect2i(x0, y0, x1 - x0, y1 - y0))
	var origin := Vector2i(veh_x - int(prop.foot.x), veh_y - int(prop.foot.y))
	_commit_sprite(slice, origin + Vector2i(x0, y0))


func _overlay_hi_hands(vpack: Dictionary) -> void:
	if render_mode != "realism" or not bool(vpack.get("hands_hi_ready", false)):
		return
	var sheet: Image = vpack.get("hands_hi")
	if sheet == null or sheet.is_empty():
		return
	var n_frames := maxi(1, int(vpack.get("wheel_hands_frames", 5)))
	var frame_w := int(vpack.get("hands_hi_frame_w", int(float(sheet.get_width()) / float(n_frames))))
	var frame_h := sheet.get_height()
	var idx := n_frames / 2
	var cell := sheet.get_region(Rect2i(idx * frame_w, 0, mini(frame_w, sheet.get_width() - idx * frame_w), frame_h))
	var wpos = vpack.get("wheel_hands_pos", vpack.get("wheel_pos", [86, 140]))
	var wcx := 86
	var wcy := 140
	if wpos is Array and wpos.size() >= 2:
		wcx = int(wpos[0])
		wcy = int(wpos[1])
	var cabin_x := 70 if aspect == "portrait" else 0
	var cabin_y := 0 if aspect == "portrait" else 120
	var center := Vector2i((cabin_x + wcx) * draw_scale, (cabin_y + wcy) * draw_scale)
	_commit_canvas_sprite(cell, center - Vector2i(cell.get_width() / 2, cell.get_height() / 2))


func _string_map(value) -> Dictionary:
	var out := {}
	if not (value is Dictionary):
		return out
	for key in value:
		var name := str(key).strip_edges()
		var path := str(value[key]).strip_edges().replace("\\", "/")
		if name != "" and path != "":
			out[name] = path
	return out


func _hi_character_root(char_id: String) -> String:
	if render_mode != "realism" or char_id == "":
		return ""
	var raw := ""
	if profile_hi_character_map.has(char_id):
		raw = str(profile_hi_character_map[char_id])
	if stage_hi_character_map.has(char_id):
		raw = str(stage_hi_character_map[char_id])
	if raw != "":
		var resolved := _resolve_dir(raw)
		return resolved if resolved != "" else raw.replace("\\", "/")
	return hi_character_dir


func _shot_requests_chase(shot: Dictionary, scene: Dictionary) -> bool:
	if str(shot.get("kind", "")) == "moto_chase" or bool(shot.get("hi_chase", false)):
		return true
	var spec: Dictionary = {}
	if scene.data.has("drive_fpv") and scene.data.drive_fpv is Dictionary:
		spec = scene.data.drive_fpv
	if shot.has("drive_fpv") and shot.drive_fpv is Dictionary:
		spec = spec.duplicate()
		for key in shot.drive_fpv:
			spec[key] = shot.drive_fpv[key]
	return _shot_chase_exterior(shot, spec)


func _shot_chase_exterior(shot: Dictionary, spec: Dictionary) -> bool:
	if str(shot.get("kind", "")) == "moto_chase" or bool(shot.get("hi_chase", false)):
		return true
	if bool(spec.get("chase_exterior", false)) or bool(spec.get("hi_chase", false)):
		return true
	var mode := str(spec.get("mode", ""))
	return mode == "moto_chase" or mode == "suv_chase"


func _paint_native_drive(shot: Dictionary, spec: Dictionary, vpack: Dictionary) -> bool:
	if render_mode != "realism" or aspect != "landscape" or view_w < 1280 or view_h < 720:
		return false
	var plate := _blank_image()
	if _shot_chase_exterior(shot, spec):
		plate = _compose_chase_plate(shot, spec)
		if plate.get_width() < 100:
			return false
		_native_plate = plate
		print("hi-chase native ", plate.get_width(), "x", plate.get_height(), " u ", snapped(_shot_u(shot, spec), 0.01))
		return true
	if str(spec.get("mode", "car_fpv")) != "car_fpv" or not bool(spec.get("cockpit", true)):
		return false
	if not bool(vpack.get("hands_hi_ready", false)):
		return false
	var cockpit_path := str(vpack.get("hands_hi_path", "")).get_base_dir().path_join("cockpit_hi.png")
	if not FileAccess.file_exists(cockpit_path):
		return false
	plate = _compose_cockpit_plate(shot, spec, vpack, cockpit_path)
	if plate.get_width() < 100:
		return false
	_native_plate = plate
	print("hi-cockpit native ", plate.get_width(), "x", plate.get_height(), " gear ", _steer_gear(spec), " behind ", snapped(_behind_m(spec), 0.1))
	return true


func _art_root() -> String:
	return library.get_base_dir().replace("\\", "/")


func _realism_pass_dir() -> String:
	if stage.get("asset_profile") in ["wasteland_v7", "ming_adult_cast"]:
		return ""
	# Compiled stages keep library/ beside the stage, not beside the project.
	var cursor := library.replace("\\", "/")
	for _step in 8:
		var candidate := cursor.path_join("output/stage7/realism_pass")
		if DirAccess.open(candidate) != null:
			return candidate
		var parent := cursor.get_base_dir()
		if parent == "" or parent == cursor:
			break
		cursor = parent
	return ""


func _chase_dir(shot: Dictionary) -> String:
	var raw := ""
	if shot.has("hi_chase_dir") and str(shot.get("hi_chase_dir", "")).strip_edges() != "":
		raw = str(shot.get("hi_chase_dir", ""))
	elif str(stage.get("hi_chase_dir", "")).strip_edges() != "":
		raw = str(stage.get("hi_chase_dir", ""))
	if raw != "":
		var resolved := _resolve_dir(raw)
		return resolved if resolved != "" else raw.replace("\\", "/")
	if stage.get("asset_profile") == "wasteland_v7":
		return library.path_join("vehicles/chase")
	var pass_dir := _realism_pass_dir()
	if pass_dir != "":
		return pass_dir.path_join("phase2/chase")
	return _art_root().path_join("output/stage7/realism_pass/phase2/chase")


func _hi_road_file(shot: Dictionary, spec: Dictionary) -> String:
	var raw := ""
	if str(spec.get("hi_road_bg", "")).strip_edges() != "":
		raw = str(spec.get("hi_road_bg", ""))
	elif str(shot.get("hi_road_bg", "")).strip_edges() != "":
		raw = str(shot.get("hi_road_bg", ""))
	elif str(stage.get("hi_road_bg", "")).strip_edges() != "":
		raw = str(stage.get("hi_road_bg", ""))
	if raw.strip_edges() != "":
		return _resolve_art_path(raw)
	return _chase_dir(shot).path_join("highway_forward_1280x720.png")


func _cockpit_meta() -> Dictionary:
	if _cockpit_meta_ready:
		return _cockpit_meta_cache
	_cockpit_meta_ready = true
	var pass_dir := _realism_pass_dir()
	var path := pass_dir.path_join("phase2/cockpit/cockpit_hi_meta.json") if pass_dir != "" else ""
	if path == "" or not FileAccess.file_exists(path):
		path = _art_root().path_join("output/stage7/realism_pass/phase2/cockpit/cockpit_hi_meta.json")
	if FileAccess.file_exists(path):
		_cockpit_meta_cache = _read_json(path)
	return _cockpit_meta_cache


func _pair_f(value, fallback_x: float, fallback_y: float) -> Vector2:
	if value is Array and value.size() >= 2:
		return Vector2(float(value[0]), float(value[1]))
	return Vector2(fallback_x, fallback_y)


func _rect4(value, fallback: Array) -> Array:
	if value is Array and value.size() >= 4:
		return [int(value[0]), int(value[1]), int(value[2]), int(value[3])]
	return fallback


func _look_yaw_pitch(spec: Dictionary) -> Vector2:
	var yaw := float(spec.get("head_yaw_deg", 0.0))
	var pitch := float(spec.get("head_pitch_deg", 0.0))
	if spec.has("look_yaw"):
		yaw = float(spec.get("look_yaw", yaw))
	if spec.has("look_pitch"):
		pitch = float(spec.get("look_pitch", pitch))
	pitch += float(spec.get("pitch", 0.0))
	pitch += float(spec.get("brake_pitch", 0.0))
	return Vector2(clampf(yaw, -28.0, 28.0), clampf(pitch, -12.0, 12.0))


func _steer_gear(spec: Dictionary) -> int:
	var steer := float(spec.get("steer", spec.get("steer_norm", 0.0)))
	var keys = spec.get("steer_keyframes", [])
	if keys is Array and not keys.is_empty():
		steer = float(_drive_fx()._keyframes_value(keys, frame, steer))
	if absf(steer) > 1.5:
		steer = clampf(steer / 12.0, -1.0, 1.0)
	steer = clampf(steer, -1.0, 1.0)
	var frames := 5
	return clampi(roundi((steer + 1.0) * float(frames - 1) * 0.5), 0, frames - 1)


func _behind_m(spec: Dictionary) -> float:
	var active := false
	var behind := 18.0
	var chase = spec.get("chase", {})
	if chase is Dictionary and not chase.is_empty():
		active = true
		behind = float(chase.get("behind_m", behind))
		var keys = chase.get("behind_keyframes", [])
		if keys is Array and not keys.is_empty():
			behind = _drive_fx()._keyframes_value(keys, frame, behind)
	if spec.has("behind_m"):
		active = true
		behind = float(spec.get("behind_m", behind))
	if spec.has("pursuer"):
		active = true
	if not active:
		return -1.0
	return clampf(behind, 3.0, 80.0)


func _shot_u(shot: Dictionary, spec: Dictionary) -> float:
	if spec.has("u"):
		return clampf(float(spec.get("u", 0.0)), 0.0, 1.0)
	if shot.has("u"):
		return clampf(float(shot.get("u", 0.0)), 0.0, 1.0)
	var start := int(shot.get("start_frame", 0))
	var finish := int(shot.get("end_frame", start + 1))
	return clampf(float(frame - start) / float(maxi(1, finish - start - 1)), 0.0, 1.0)


func _blank_image() -> Image:
	return Image.create_empty(1, 1, false, Image.FORMAT_RGBA8)


func _cover_shift(src: Image, dest_w: int, dest_h: int, zoom: float, shift_x: float, shift_y: float, bottom: bool) -> Image:
	var sw := src.get_width()
	var sh := src.get_height()
	if sw < 2 or sh < 2:
		return _blank_image()
	var crop_w := clampi(int(float(sw) / maxf(1.001, zoom)), 1, sw)
	var crop_h := clampi(int(float(sh) / maxf(1.001, zoom)), 1, sh)
	var max_x := maxi(0, sw - crop_w)
	var max_y := maxi(0, sh - crop_h)
	var x := clampi(roundi(float(max_x) * 0.5 + shift_x), 0, max_x)
	var y := max_y
	if not bottom:
		y = clampi(roundi(float(max_y) * 0.5 + shift_y), 0, max_y)
	else:
		y = clampi(max_y + roundi(shift_y), 0, max_y)
	var piece := src.get_region(Rect2i(x, y, crop_w, crop_h))
	if piece.get_width() != dest_w or piece.get_height() != dest_h:
		piece.resize(dest_w, dest_h, Image.INTERPOLATE_LANCZOS)
	return piece


func _blend_at(dst: Image, src: Image, at: Vector2i) -> void:
	var sx := 0
	var sy := 0
	var dx := at.x
	var dy := at.y
	if dx < 0:
		sx = -dx
		dx = 0
	if dy < 0:
		sy = -dy
		dy = 0
	var bw := mini(src.get_width() - sx, dst.get_width() - dx)
	var bh := mini(src.get_height() - sy, dst.get_height() - dy)
	if bw > 0 and bh > 0:
		dst.blend_rect(src, Rect2i(sx, sy, bw, bh), Vector2i(dx, dy))


func _frame_rect(im: Image, x: int, y: int, w: int, h: int, thick: int) -> void:
	var box := Rect2i(x, y, w, h).intersection(Rect2i(0, 0, im.get_width(), im.get_height()))
	if box.size.x < thick * 2 or box.size.y < thick * 2:
		return
	var col := Color8(10, 12, 14, 255)
	im.fill_rect(Rect2i(box.position.x, box.position.y, box.size.x, thick), col)
	im.fill_rect(Rect2i(box.position.x, box.position.y + box.size.y - thick, box.size.x, thick), col)
	im.fill_rect(Rect2i(box.position.x, box.position.y, thick, box.size.y), col)
	im.fill_rect(Rect2i(box.position.x + box.size.x - thick, box.position.y, thick, box.size.y), col)


func _heat_shimmer(im: Image) -> void:
	var width := im.get_width()
	var height := im.get_height()
	for band in 3:
		var y := 488 + band * 24 + posmod(frame * 3 + band * 5, 8)
		for x in range(160, width - 160):
			var yy := y + roundi(sin(float(x) * 0.04 + float(frame) * 0.6 + float(band)) * 1.0)
			if yy < 0 or yy >= height:
				continue
			var color := im.get_pixel(x, yy)
			im.set_pixel(x, yy, Color8(mini(255, color.r8 + 5), mini(255, color.g8 + 2), color.b8, 255))


func _soft_ellipse(width: int) -> Image:
	width = clampi(width, 18, 460)
	var key := "ell%d" % width
	if _shadow_stamp.has(key) and _shadow_stamp[key] is Image:
		return _shadow_stamp[key]
	var rh := maxi(6, int(float(width) * 0.16))
	var img := Image.create_empty(width, rh, false, Image.FORMAT_RGBA8)
	var cx := float(width) * 0.5
	var cy := float(rh) * 0.5
	for y in rh:
		for x in width:
			var nx := (float(x) + 0.5 - cx) / cx
			var ny := (float(y) + 0.5 - cy) / maxf(1.0, cy)
			var dist := nx * nx + ny * ny
			if dist >= 1.0:
				continue
			var fade := (1.0 - dist) * (1.0 - dist)
			img.set_pixel(x, y, Color8(0, 0, 0, clampi(roundi(fade * 140.0), 0, 160)))
	_shadow_stamp[key] = img
	return img


func _opaque_contact(src: Image) -> Vector2i:
	var used := src.get_used_rect()
	if used.size.x < 1 or used.size.y < 1:
		return Vector2i(int(src.get_width() / 2.0), src.get_height() - 1)
	var y1 := used.position.y + used.size.y - 1
	var y0 := maxi(used.position.y, y1 - 3)
	var sum := 0
	var count := 0
	for y in range(y0, y1 + 1):
		for x in range(used.position.x, used.position.x + used.size.x):
			if src.get_pixel(x, y).a8 > 16:
				sum += x
				count += 1
	var cx := used.position.x + int(used.size.x / 2.0)
	if count > 0:
		cx = int(float(sum) / float(count))
	return Vector2i(cx, y1)


func _scaled_cutout(path: String, target_h: int) -> Dictionary:
	var key := path + "@" + str(target_h)
	if _cutout_cache.has(key):
		return _cutout_cache[key]
	var src := _hi_rgba(path)
	var used := src.get_used_rect()
	var opaque_h := maxi(1, used.size.y)
	var scale := float(maxi(2, target_h)) / float(opaque_h)
	var dw := maxi(1, roundi(float(src.get_width()) * scale))
	var dh := maxi(1, roundi(float(src.get_height()) * scale))
	var contact := _opaque_contact(src)
	var scaled := src.duplicate()
	scaled.resize(dw, dh, Image.INTERPOLATE_LANCZOS)
	var info := {
		"image": scaled,
		"ax": roundi(float(contact.x) * scale),
		"ay": roundi(float(contact.y) * scale),
	}
	_cutout_cache[key] = info
	return info


func _place_cutout(dst: Image, path: String, ground_x: int, ground_y: int, target_h: int, shadow_w: int) -> void:
	if path == "" or not FileAccess.file_exists(path) or target_h < 4:
		return
	if shadow_w > 8:
		var stamp := _soft_ellipse(shadow_w)
		_blend_at(dst, stamp, Vector2i(ground_x - int(stamp.get_width() / 2.0), ground_y - int(stamp.get_height() / 2.0)))
	var info: Dictionary = _scaled_cutout(path, target_h)
	var image: Image = info.image
	_blend_at(dst, image, Vector2i(ground_x - int(info.ax), ground_y - int(info.ay)))


func _view_offsets(spec: Dictionary) -> Dictionary:
	var look := _look_yaw_pitch(spec)
	var unit := float(view_w) / 320.0
	var yaw_t := tan(deg_to_rad(look.x))
	var pitch_t := tan(deg_to_rad(look.y))
	var speed := maxf(0.5, float(spec.get("speed", 8.5)))
	var road_dx := -yaw_t * 160.0 * 0.36 * unit + sin(float(frame) * 1.7) * (1.5 + speed * 0.04)
	var road_dy := pitch_t * 160.0 * 0.42 * unit + sin(float(frame) * 2.15) * 1.4
	var cabin := Vector2(
		-yaw_t * 10.0 * unit,
		pitch_t * 3.2 * unit + sin(float(frame) * 1.25) * 1.0
	)
	var zoom := 1.055 + sin(float(frame) * 0.46) * 0.008 + clampf(speed / 220.0, 0.0, 0.016)
	return {"road_dx": road_dx, "road_dy": road_dy, "cabin": cabin, "zoom": zoom, "speed": speed}


func _compose_mirror(shot: Dictionary, mirror_w: int, mirror_h: int, behind: float) -> Image:
	var rear_path := _chase_dir(shot).path_join("highway_rear_mirror_640x240.png")
	if not FileAccess.file_exists(rear_path):
		var empty := Image.create_empty(maxi(1, mirror_w), maxi(1, mirror_h), false, Image.FORMAT_RGBA8)
		empty.fill(Color8(40, 28, 22, 255))
		return empty
	var rear := _hi_rgba(rear_path)
	var creep := sin(float(frame) * 0.37) * 6.0
	var plate := _cover_shift(rear, mirror_w, mirror_h, 1.08, creep, sin(float(frame) * 0.22) * 2.0, true)
	if behind >= 0.0:
		var t := clampf((60.0 - behind) / 48.0, 0.0, 1.0)
		t = t * t * (3.0 - 2.0 * t)
		var h_plate := lerpf(58.0, 112.0, t)
		var h_px := maxi(8, roundi(h_plate * float(mirror_h) / 240.0))
		var gx := roundi(lerpf(0.50, 0.56, t) * float(mirror_w))
		var gy := roundi(lerpf(0.72, 0.90, t) * float(mirror_h))
		_place_cutout(plate, _chase_dir(shot).path_join("moto_front_mirror_cutout.png"), gx, gy, h_px, 0)
	return plate


func _paint_hi_drive_fpv(src: Image, path: String) -> Image:
	# Windshield glass ends near y=480. highway_forward keeps its horizon near y=560,
	# so the asphalt sits behind the dash. Shift the plate up ~250px (horizon -> y=310)
	# and continue the near asphalt under the dash. A preframed highway_bg wins.
	var pass_dir := _realism_pass_dir()
	var favored := pass_dir.path_join("phase2/cockpit/raw/highway_bg.png") if pass_dir != "" else ""
	if favored == "" or not FileAccess.file_exists(favored):
		favored = _art_root().path_join("output/stage7/realism_pass/phase2/cockpit/raw/highway_bg.png")
	if FileAccess.file_exists(favored):
		return _hi_rgba(favored)
	if _forward_plate_cache is Image and _forward_plate_key == path:
		return _forward_plate_cache
	# Slide the plate up so the measured horizon (y=560) lands near y=310.
	# Only the uncovered bottom band is filled, using the nearest asphalt rows.
	var lift := 250
	var w := src.get_width()
	var h := src.get_height()
	var out := src
	if w > 8 and h > lift + 16:
		out = Image.create_empty(w, h, false, Image.FORMAT_RGBA8)
		out.blit_rect(src, Rect2i(0, lift, w, h - lift), Vector2i.ZERO)
		var band := src.get_region(Rect2i(0, h - 16, w, 16))
		band.resize(w, lift, Image.INTERPOLATE_BILINEAR)
		out.blit_rect(band, Rect2i(0, 0, w, lift), Vector2i(0, h - lift))
	_forward_plate_cache = out
	_forward_plate_key = path
	return out


func _compose_cockpit_plate(shot: Dictionary, spec: Dictionary, vpack: Dictionary, cockpit_path: String) -> Image:
	var road_path := _hi_road_file(shot, spec)
	if not FileAccess.file_exists(road_path) or not FileAccess.file_exists(cockpit_path):
		return _blank_image()
	var view := _view_offsets(spec)
	var road_src := _paint_hi_drive_fpv(_hi_rgba(road_path), road_path)
	var road := _cover_shift(road_src, 1280, 720, float(view.zoom), float(view.road_dx), float(view.road_dy), false)
	var meta := _cockpit_meta()
	var cabin: Vector2 = view.cabin
	var mirror := _rect4(meta.get("mirror_rect", null), [552, 156, 181, 74])
	var mx := int(mirror[0]) + roundi(cabin.x)
	var my := int(mirror[1]) + roundi(cabin.y)
	var mw := int(mirror[2])
	var mh := int(mirror[3])
	var glass := _compose_mirror(shot, mw, mh, _behind_m(spec))
	_blend_at(road, glass, Vector2i(mx, my))
	for side in [["left_mirror_rect", [0, 345, 42, 144], -18.0], ["right_mirror_rect", [1248, 341, 32, 142], 18.0]]:
		var side_rect := _rect4(meta.get(side[0], null), side[1])
		var side_glass := _cover_shift(
			_hi_rgba(_chase_dir(shot).path_join("highway_rear_mirror_640x240.png")),
			int(side_rect[2]), int(side_rect[3]), 1.2, float(side[2]), 0.0, true
		)
		_blend_at(road, side_glass, Vector2i(int(side_rect[0]) + roundi(cabin.x), int(side_rect[1]) + roundi(cabin.y)))
	var cockpit := _hi_rgba(cockpit_path)
	_blend_at(road, cockpit, Vector2i(roundi(cabin.x), roundi(cabin.y)))
	_frame_rect(road, mx, my, mw, mh, 2)
	var sheet = vpack.get("hands_hi")
	if not (sheet is Image):
		return road
	var n_frames := maxi(1, int(vpack.get("wheel_hands_frames", 5)))
	var frame_w := int(vpack.get("hands_hi_frame_w", int(float(sheet.get_width()) / float(n_frames))))
	var gear := clampi(_steer_gear(spec), 0, n_frames - 1)
	var cell: Image = sheet.get_region(Rect2i(gear * frame_w, 0, mini(frame_w, sheet.get_width() - gear * frame_w), sheet.get_height()))
	var hands_c := _pair_f(meta.get("hands_wheel_center_in_frame", null), float(cell.get_width()) * 0.5, float(cell.get_height()) * 0.5)
	var hands_r := float(meta.get("hands_wheel_radius_in_frame", 200.7))
	var wheel_r := float(meta.get("wheel_radius", 230.0))
	var scale := wheel_r / maxf(1.0, hands_r)
	var scaled: Image = cell.duplicate()
	scaled.resize(maxi(1, roundi(float(cell.get_width()) * scale)), maxi(1, roundi(float(cell.get_height()) * scale)), Image.INTERPOLATE_LANCZOS)
	var wheel := _pair_f(meta.get("wheel_center", null), 391.0, 581.0) + cabin
	var dest := wheel - Vector2(hands_c.x * scale, hands_c.y * scale)
	_blend_at(road, scaled, Vector2i(roundi(dest.x), roundi(dest.y)))
	return road


func _chase_spots(shot: Dictionary) -> Dictionary:
	var suv := {"x": 630, "y": 708, "h": 175}
	var moto := {"x": 860, "y": 718, "h": 145}
	var path := _chase_dir(shot).path_join("chase_assets_meta.json")
	if FileAccess.file_exists(path):
		var data := _read_json(path)
		var layout = data.get("layout", {})
		if layout is Dictionary:
			var exterior = layout.get("exterior", {})
			if exterior is Dictionary:
				if exterior.get("suv") is Dictionary:
					suv = exterior.get("suv")
				if exterior.get("moto") is Dictionary:
					moto = exterior.get("moto")
	return {"suv": suv, "moto": moto}


func _compose_chase_plate(shot: Dictionary, spec: Dictionary) -> Image:
	var road_path := _hi_road_file(shot, spec)
	if not FileAccess.file_exists(road_path):
		return _blank_image()
	var view := _view_offsets(spec)
	var u := _shot_u(shot, spec)
	var zoom := 1.028 + sin(float(frame) * 0.51) * 0.008 + u * 0.012
	var road := _cover_shift(_hi_rgba(road_path), 1280, 720, zoom, sin(float(frame) * 1.4) * 2.5, sin(float(frame) * 1.9) * 0.6, true)
	_heat_shimmer(road)
	var spots := _chase_spots(shot)
	var suv: Dictionary = spots.suv
	var moto: Dictionary = spots.moto
	var folder := _chase_dir(shot)
	var suv_h := int(suv.get("h", 175))
	_place_cutout(road, folder.path_join("suv_rear3q_cutout.png"), int(suv.get("x", 630)), int(suv.get("y", 708)), suv_h, roundi(float(suv_h) * 0.85))
	var ease := smoothstep(0.0, 1.0, u)
	var moto_h := roundi(lerpf(86.0, float(moto.get("h", 145)), ease))
	var moto_x := roundi(lerpf(1040.0, float(moto.get("x", 860)), ease))
	var moto_y := roundi(lerpf(648.0, float(moto.get("y", 718)), ease))
	_place_cutout(road, folder.path_join("moto_rear3q_cutout.png"), moto_x, moto_y, moto_h, roundi(float(moto_h) * 0.62))
	return road


func _paint_closeup_rain(local: int) -> void:
	for i in 22:
		var salt := posmod(i * 97 + 13, 997)
		var travel := posmod(local * 17 + salt, view_h + 30) - 10
		var x := float(posmod(salt * 13 + i * 41, maxi(1, view_w)))
		var y := float(travel)
		var length := 12.0 + float(posmod(salt, 16))
		draw_line(Vector2(x, y), Vector2(x - 2.2, y + length), Color(0.78, 0.84, 0.9, 0.22), 1.0)

func _color_far(color: Color, bg: Color) -> bool:
	return absi(color.r8 - bg.r8) + absi(color.g8 - bg.g8) + absi(color.b8 - bg.b8) > 40


func _cut_figure(plate: Image) -> Image:
	var src := plate
	if src.get_format() != Image.FORMAT_RGBA8:
		src = src.duplicate()
		src.convert(Image.FORMAT_RGBA8)
	var width := src.get_width()
	var height := src.get_height()
	var bg: Color = src.get_pixel(0, 0)
	var use_alpha := bg.a8 == 0
	var row_keep: Array = []
	row_keep.resize(height)
	# A full studio plate has a floor band. A tight action crop does not; its outstretched arm is a wide row.
	var drop_wide := not (use_alpha and width < 700 and height < 800)
	for y in height:
		var count := 0
		for x in width:
			var color: Color = src.get_pixel(x, y)
			var hit := color.a8 > 16 if use_alpha else _color_far(color, bg)
			if hit:
				count += 1
		row_keep[y] = count > 0 and (not drop_wide or count < int(float(width) * 0.35))
	var min_x := width
	var min_y := height
	var max_x := -1
	var max_y := -1
	for y in height:
		if not bool(row_keep[y]):
			continue
		for x in width:
			var color: Color = src.get_pixel(x, y)
			var hit := color.a8 > 16 if use_alpha else _color_far(color, bg)
			if not hit:
				continue
			if x < min_x:
				min_x = x
			if y < min_y:
				min_y = y
			if x > max_x:
				max_x = x
			if y > max_y:
				max_y = y
	if max_x < min_x or max_y < min_y:
		return src
	var figure := Image.create_empty(max_x - min_x + 1, max_y - min_y + 1, false, Image.FORMAT_RGBA8)
	for y in figure.get_height():
		for x in figure.get_width():
			var color: Color = src.get_pixel(min_x + x, min_y + y)
			var hit := color.a8 > 16 if use_alpha else _color_far(color, bg)
			if hit and bool(row_keep[min_y + y]):
				figure.set_pixel(x, y, Color8(color.r8, color.g8, color.b8, 255))
	return figure


func _hi_body_plate(char_id: String, dir_name: String):
	var root := _hi_character_root(char_id)
	if render_mode != "realism" or root == "":
		return null
	var key := char_id + "|" + dir_name + "|" + root
	if _hi_figure_cache.has(key):
		var cached = _hi_figure_cache[key]
		if cached is Image:
			return cached
		return null
	var named := root.path_join(char_id + "_" + dir_name + ".png")
	var body := root.path_join(char_id + "_body_hi.png")
	var path := named if FileAccess.file_exists(named) else body
	if not FileAccess.file_exists(path):
		_hi_figure_cache[key] = false
		print("hi-body missing ", char_id, " ", dir_name, " looked ", named)
		return null
	var plate := Image.load_from_file(path)
	if plate == null or plate.is_empty():
		_hi_figure_cache[key] = false
		return null
	if plate.get_width() <= 64 or plate.get_height() <= 96:
		_hi_figure_cache[key] = false
		print("hi-body too small ", path, " ", plate.get_width(), "x", plate.get_height())
		return null
	var figure: Image = _cut_figure(plate)
	_hi_figure_cache[key] = figure
	print("hi-body ", char_id, " ", dir_name, " source ", figure.get_width(), "x", figure.get_height(), " file ", path)
	return figure


func _figure_sole_x(figure: Image) -> int:
	var height := figure.get_height()
	var width := figure.get_width()
	var sum_x := 0
	var count := 0
	var y0 := maxi(0, height - 8)
	for y in range(y0, height):
		for x in width:
			var color: Color = figure.get_pixel(x, y)
			if color.a8 > 16:
				sum_x += x
				count += 1
	if count == 0:
		return width / 2
	return sum_x / count


func _head_turn_plate() -> String:
	var shot := _shot_for(frame)
	var start := int(shot.get("start_frame", 0))
	var end_frame := int(shot.get("end_frame", start + 1))
	var span := maxi(1, end_frame - start)
	var u := clampf(float(frame - start) / float(span), 0.0, 0.999)
	# Goggle front, then the side that shows nose, lip and chin, then that body again.
	var names: Array = ["front", "three_quarter", "side", "three_quarter", "side"]
	return str(names[mini(names.size() - 1, int(u * float(names.size())))])


func _load_stage_hi_fields() -> void:
	stage_hi_bg = str(stage.get("hi_bg_path", "")).replace("\\", "/")
	stage_hi_bg_skip_set = stage.has("hi_bg_skip_occluders")
	stage_hi_bg_skip = bool(stage.get("hi_bg_skip_occluders", false))
	stage_hi_prop_dir = str(stage.get("hi_prop_dir", "")).replace("\\", "/")
	var raw_overrides = stage.get("hi_prop_overrides", {})
	stage_hi_prop_overrides = raw_overrides if raw_overrides is Dictionary else {}
	stage_hi_character_map = _string_map(stage.get("hi_character_map", {}))


func _path_is_abs(path: String) -> bool:
	if path.begins_with("/") or path.begins_with("res://"):
		return true
	return path.length() > 2 and path.substr(1, 1) == ":"


func _resolve_art_path(path: String) -> String:
	var cleaned := path.replace("\\", "/").strip_edges()
	if cleaned == "":
		return ""
	if cleaned.begins_with("res://"):
		return ProjectSettings.globalize_path(cleaned).replace("\\", "/")
	if FileAccess.file_exists(cleaned):
		return cleaned
	var joined := stage_dir.path_join(cleaned).replace("\\", "/")
	if FileAccess.file_exists(joined):
		return joined
	return cleaned


func _resolve_dir(path: String) -> String:
	var cleaned := path.replace("\\", "/").strip_edges()
	if cleaned == "":
		return ""
	if DirAccess.open(cleaned) != null:
		return cleaned
	var joined := stage_dir.path_join(cleaned).replace("\\", "/")
	if DirAccess.open(joined) != null:
		return joined
	return ""


func _active_hi_prop_dir() -> String:
	var raw := stage_hi_prop_dir if stage_hi_prop_dir != "" else profile_hi_prop_dir
	return _resolve_dir(raw)


func _active_hi_overrides() -> Dictionary:
	var merged := {}
	for key in profile_hi_prop_overrides:
		merged[str(key)] = str(profile_hi_prop_overrides[key])
	for key in stage_hi_prop_overrides:
		merged[str(key)] = str(stage_hi_prop_overrides[key])
	return merged


func _hi_bg_spec(shot: Dictionary) -> Dictionary:
	var path := profile_hi_bg
	var skip := profile_hi_bg_skip
	if stage_hi_bg != "":
		path = stage_hi_bg
	if stage_hi_bg_skip_set:
		skip = stage_hi_bg_skip
	if shot.has("hi_bg_path") and str(shot.get("hi_bg_path", "")).strip_edges() != "":
		path = str(shot.get("hi_bg_path", ""))
	if shot.has("hi_bg_skip_occluders"):
		skip = bool(shot.get("hi_bg_skip_occluders"))
	path = _resolve_art_path(path)
	var ready := render_mode == "realism" and path != "" and FileAccess.file_exists(path)
	return {"path": path, "skip_occluders": skip, "ready": ready}


func _scale_lanczos(image: Image, dest_w: int, dest_h: int) -> Image:
	var copy := image.duplicate()
	if copy.get_width() == dest_w and copy.get_height() == dest_h:
		return copy
	copy.resize(maxi(1, dest_w), maxi(1, dest_h), Image.INTERPOLATE_LANCZOS)
	return copy


func _load_hi_bg_plate(spec: Dictionary) -> Image:
	var dest_w := master.get_width() * draw_scale
	var dest_h := master.get_height() * draw_scale
	var key := "%s|%d|%d" % [str(spec.get("path", "")), dest_w, dest_h]
	if _hi_bg_cache.has(key) and _hi_bg_cache[key] is Image:
		return (_hi_bg_cache[key] as Image).duplicate()
	var image := _load_image(str(spec.get("path", "")), false)
	var scaled := _scale_lanczos(image, dest_w, dest_h)
	_hi_bg_cache[key] = scaled
	print("hi-bg ", spec.get("path", ""), " ", image.get_width(), "x", image.get_height(), " -> ", dest_w, "x", dest_h)
	return scaled.duplicate()


func _pair_i(value, fallback_x: int, fallback_y: int) -> Vector2i:
	if value is Array and value.size() >= 2:
		return Vector2i(int(value[0]), int(value[1]))
	return Vector2i(fallback_x, fallback_y)


func _hi_rgba(path: String) -> Image:
	if _hi_frame_cache.has(path) and _hi_frame_cache[path] is Image:
		return _hi_frame_cache[path]
	var image := _load_image(path, false)
	_hi_frame_cache[path] = image
	return image


func _ensure_hi_prop_index() -> void:
	if _hi_prop_index_ready:
		return
	_hi_prop_index_ready = true
	var folder_path := _active_hi_prop_dir()
	if folder_path == "":
		return
	var folder := DirAccess.open(folder_path)
	if folder == null:
		return
	for fname in folder.get_files():
		var name := str(fname)
		if not name.ends_with("_hi_meta.json"):
			continue
		var full := folder_path.path_join(name).replace("\\", "/")
		var data := _read_json(full)
		if data.is_empty():
			continue
		var pid := str(data.get("prop_id", "")).strip_edges()
		if pid == "":
			pid = name.trim_suffix("_hi_meta.json")
		if pid == "" or _hi_prop_index.has(pid):
			continue
		data["__path"] = full
		_hi_prop_index[pid] = data


func _hi_prop_meta(prop_id: String):
	if render_mode != "realism" or prop_id == "":
		return null
	if _hi_prop_meta_cache.has(prop_id):
		var cached = _hi_prop_meta_cache[prop_id]
		if cached is Dictionary:
			return cached
		return null
	var overrides := _active_hi_overrides()
	if overrides.has(prop_id):
		var override_path := _resolve_art_path(str(overrides[prop_id]))
		if override_path != "" and FileAccess.file_exists(override_path):
			var overridden := _read_json(override_path)
			if not overridden.is_empty():
				overridden["__path"] = override_path
				_hi_prop_meta_cache[prop_id] = overridden
				return overridden
	var folder := _active_hi_prop_dir()
	if folder != "":
		var direct := folder.path_join(prop_id + "_hi_meta.json").replace("\\", "/")
		if FileAccess.file_exists(direct):
			var named := _read_json(direct)
			if not named.is_empty():
				named["__path"] = direct
				_hi_prop_meta_cache[prop_id] = named
				return named
	_ensure_hi_prop_index()
	if _hi_prop_index.has(prop_id):
		_hi_prop_meta_cache[prop_id] = _hi_prop_index[prop_id]
		return _hi_prop_index[prop_id]
	_hi_prop_meta_cache[prop_id] = false
	return null


func _hi_state_file(meta: Dictionary, state: String) -> String:
	var states = meta.get("states", {})
	if not (states is Dictionary):
		return ""
	var file := ""
	if states.has(state):
		file = str(states[state]).strip_edges()
	elif states.has("default"):
		file = str(states["default"]).strip_edges()
	if file == "":
		return ""
	if _path_is_abs(file):
		var absolute := file.replace("\\", "/")
		if FileAccess.file_exists(absolute):
			return absolute
	var base := str(meta.get("__path", "")).get_base_dir()
	var joined := base.path_join(file).replace("\\", "/")
	if FileAccess.file_exists(joined):
		return joined
	return _resolve_art_path(file)


func _commit_hi_prop(prop_id: String, state: String, x: int, y: int, flip: bool) -> bool:
	if render_mode != "realism":
		return false
	var meta = _hi_prop_meta(prop_id)
	if meta == null or not (meta is Dictionary):
		return false
	var path := _hi_state_file(meta, state)
	if path == "" or not FileAccess.file_exists(path):
		return false
	var image := _hi_rgba(path)
	if image.get_width() <= 1 or image.get_height() <= 1:
		return false
	var foot := _pair_i(meta.get("foot", null), int(image.get_width() / 2), image.get_height() - 1)
	var placed := image
	var anchor_x := foot.x
	if flip:
		placed = image.duplicate()
		placed.flip_x()
		anchor_x = placed.get_width() - 1 - foot.x
	var pos := Vector2i(x * draw_scale - anchor_x, y * draw_scale - foot.y)
	_commit_canvas_sprite(placed, pos)
	return true


func _hi_sequence_index(local: int, fps: float, loop: bool, count: int) -> int:
	var total := maxi(1, count)
	var tick := int(float(local) * fps / 24.0)
	if loop:
		return posmod(tick, total)
	return mini(maxi(0, tick), total - 1)


func _actor_manifest(char_id: String):
	var root := _hi_character_root(char_id)
	if render_mode != "realism" or root == "" or char_id == "":
		return null
	var key := char_id + "|" + root
	if _actor_manifest_cache.has(key):
		var cached = _actor_manifest_cache[key]
		if cached is Dictionary:
			return cached
		return null
	var named := root.path_join(char_id + "_frames.json").replace("\\", "/")
	var generic := root.path_join("actor_frames.json").replace("\\", "/")
	if FileAccess.file_exists(named):
		var named_data := _read_json(named)
		if named_data.is_empty():
			_actor_manifest_cache[key] = false
			return null
		named_data["__path"] = named
		_actor_manifest_cache[key] = named_data
		print("hi-seq manifest ", char_id, " ", named)
		return named_data
	if FileAccess.file_exists(generic):
		var data := _read_json(generic)
		var owner := str(data.get("char_id", ""))
		if owner == "" or owner == char_id:
			data["__path"] = generic
			_actor_manifest_cache[key] = data
			print("hi-seq manifest ", char_id, " ", generic)
			return data
	_actor_manifest_cache[key] = false
	return null


func _manifest_frame_file(manifest_path: String, entry) -> String:
	var file := ""
	if entry is String:
		file = str(entry)
	elif entry is Dictionary:
		file = str(entry.get("file", ""))
	file = file.strip_edges().replace("\\", "/")
	if file == "":
		return ""
	if _path_is_abs(file):
		return file
	return manifest_path.get_base_dir().path_join(file).replace("\\", "/")


func _hi_event_action(actor_id: String, timeline: int) -> Dictionary:
	var shot := _shot_for(timeline)
	var chosen := ""
	var start := 0
	var explicit := -1
	var found := false
	for ev in shot.get("events", []):
		if not (ev is Dictionary):
			continue
		var ev_frame := int(ev.get("frame", 0))
		if ev_frame > timeline:
			break
		var who := str(ev.get("actor", ""))
		if who == "":
			who = str(ev.get("target", ""))
		if who != "" and who != actor_id:
			continue
		var hi := ""
		if str(ev.get("hi_action", "")).strip_edges() != "":
			hi = str(ev.get("hi_action", "")).strip_edges()
		elif str(ev.get("op", "")) == "hi_action":
			hi = str(ev.get("action", "")).strip_edges()
		if hi == "":
			continue
		if hi != chosen:
			chosen = hi
			start = ev_frame
		found = true
		if ev_frame == timeline and ev.has("hi_frame"):
			explicit = maxi(0, int(ev.get("hi_frame", 0)))
	if not found:
		return {}
	return {"name": chosen, "local": maxi(0, timeline - start), "index": explicit}


func _select_manifest_frame(manifest: Dictionary, track_action: String, dir_name: String, pose_name: String, local: int, actor_id: String, timeline: int) -> Dictionary:
	var actions = manifest.get("actions", {})
	if not (actions is Dictionary):
		actions = {}
	var dirs = manifest.get("dirs", {})
	if not (dirs is Dictionary):
		dirs = {}
	var event := _hi_event_action(actor_id, timeline)
	var action_name := ""
	var use_local := local
	var explicit := -1
	if not event.is_empty() and actions.has(str(event.get("name", ""))):
		action_name = str(event.get("name", ""))
		use_local = int(event.get("local", 0))
		explicit = int(event.get("index", -1))
	elif actions.has(track_action):
		action_name = track_action
	elif (track_action == "look_around" or track_action == "head_turn") and actions.has("head_turn"):
		action_name = "head_turn"
	elif pose_name != "" and actions.has(pose_name):
		action_name = pose_name
	var manifest_path := str(manifest.get("__path", ""))
	if action_name != "":
		var spec = actions[action_name]
		if spec is Dictionary:
			var frames = spec.get("frames", [])
			if frames is Array and not frames.is_empty():
				var fps := float(spec.get("fps", 1))
				var loop := bool(spec.get("loop", false))
				var index := _hi_sequence_index(use_local, fps, loop, frames.size())
				if explicit >= 0:
					index = mini(explicit, frames.size() - 1)
				var entry = frames[index]
				var file := _manifest_frame_file(manifest_path, entry)
				if file == "":
					return {}
				var foot = null
				if entry is Dictionary and entry.has("foot"):
					foot = entry.get("foot")
				return {"file": file, "foot": foot, "index": index, "action": action_name}
	var dir_key := ""
	if pose_name != "" and dirs.has(pose_name):
		dir_key = pose_name
	elif dirs.has(dir_name):
		dir_key = dir_name
	elif dirs.has("side"):
		dir_key = "side"
	if dir_key == "":
		return {}
	var dir_entry = dirs[dir_key]
	var dir_file := _manifest_frame_file(manifest_path, dir_entry)
	if dir_file == "":
		return {}
	var dir_foot = null
	if dir_entry is Dictionary and dir_entry.has("foot"):
		dir_foot = dir_entry.get("foot")
	return {"file": dir_file, "foot": dir_foot, "index": 0, "action": dir_key}


func _commit_hi_sequence(actor: Dictionary, actor_id: String, dir_name: String, flip_side: bool, foot_x: int, foot_y: int, track_action: String, pose_name: String, local: int, timeline: int) -> bool:
	var manifest = _actor_manifest(str(actor.id))
	if manifest == null or not (manifest is Dictionary):
		return false
	var picked := _select_manifest_frame(manifest, track_action, dir_name, pose_name, local, actor_id, timeline)
	if picked.is_empty():
		return false
	var path := str(picked.get("file", ""))
	if path == "" or not FileAccess.file_exists(path):
		return false
	var figure := _hi_rgba(path)
	if figure.get_width() <= 1 or figure.get_height() <= 1:
		return false
	var anchor := _pair_i(picked.get("foot", null), int(figure.get_width() / 2), figure.get_height() - 1)
	var body_h := int(actor.get("height_px", actor.foot.y))
	if body_h < 8:
		body_h = int(actor.foot.y)
	var canvas_h := body_h * draw_scale
	var target_h := int(manifest.get("target_height_px", 0))
	var dest_h := target_h if target_h > 0 else canvas_h
	var src_h := figure.get_height()
	var src_w := figure.get_width()
	var normalized := src_h == dest_h or src_h == canvas_h
	var placed := figure
	var anchor_x := anchor.x
	var anchor_y := anchor.y
	if not normalized and src_h > 0 and dest_h > 0:
		var dest_w := maxi(1, int(float(src_w) * float(dest_h) / float(src_h)))
		placed = _scale_lanczos(figure, dest_w, dest_h)
		anchor_x = int(float(anchor.x) * float(dest_h) / float(src_h))
		anchor_y = int(float(anchor.y) * float(dest_h) / float(src_h))
	if flip_side:
		if placed == figure:
			placed = figure.duplicate()
		placed.flip_x()
		anchor_x = placed.get_width() - 1 - anchor_x
	var pos := Vector2i(foot_x * draw_scale - anchor_x, foot_y * draw_scale - anchor_y)
	_commit_canvas_sprite(placed, pos)
	print("hi-seq ", actor.id, " ", picked.get("action", ""), " #", int(picked.get("index", 0)), " at ", pos.x, ",", pos.y)
	return true


func _commit_hi_body(actor: Dictionary, actor_id: String, dir_name: String, flip_side: bool, foot_x: int, foot_y: int, keep_ratio: float, track_action: String, pose_name: String, local: int, timeline: int) -> bool:
	if _commit_hi_sequence(actor, actor_id, dir_name, flip_side, foot_x, foot_y, track_action, pose_name, local, timeline):
		return true
	var action_name := pose_name
	var loaded = null
	if action_name != "":
		loaded = _hi_body_plate(str(actor.id), action_name)
	if loaded == null or not (loaded is Image):
		loaded = _hi_body_plate(str(actor.id), dir_name)
	if loaded == null or not (loaded is Image):
		return false
	var figure: Image = loaded
	var body_h := int(actor.get("height_px", actor.foot.y))
	if body_h < 8:
		body_h = int(actor.foot.y)
	var dest_h := maxi(1, body_h * draw_scale)
	var dest_w := maxi(1, int(float(figure.get_width()) * float(dest_h) / float(figure.get_height())))
	var scaled := _scale_image(figure, dest_w, dest_h)
	if flip_side:
		scaled.flip_x()
	if keep_ratio < 0.99:
		var keep_h := maxi(1, int(float(scaled.get_height()) * keep_ratio))
		scaled = scaled.get_region(Rect2i(0, 0, scaled.get_width(), keep_h))
	# Action plates are wider on the reaching side. Pin the sole, not the bbox center.
	var anchor_x := scaled.get_width() / 2
	if action_name != "":
		anchor_x = _figure_sole_x(scaled)
	var place_x := foot_x
	# Legacy plates only. actor_frames.json returns above and must not take this nudge.
	# Seven logical pixels puts an uncut reach plate's fingertips on the door edge.
	if action_name == "door_open" and flip_side:
		place_x += 7
	var pos := Vector2i(place_x * draw_scale - anchor_x, foot_y * draw_scale - scaled.get_height())
	_commit_canvas_sprite(scaled, pos)
	print("hi-body placed ", actor.id, " canvas ", scaled.get_width(), "x", scaled.get_height(), " at ", pos.x, ",", pos.y)
	return true


func _landmark_point(data: Dictionary, key: String):
	var direct = data.get(key, null)
	if direct is Dictionary and direct.has("x") and direct.has("y"):
		return Vector2i(int(direct.x), int(direct.y))
	var marks = data.get("landmarks", null)
	if marks is Dictionary:
		var pair = marks.get(key, null)
		if pair is Array and pair.size() >= 2:
			return Vector2i(int(pair[0]), int(pair[1]))
	return null


func _sample_interp() -> int:
	if integer_scale or draw_scale == 1:
		return Image.INTERPOLATE_NEAREST
	return Image.INTERPOLATE_LANCZOS


func _scale_image(image: Image, dest_w: int, dest_h: int) -> Image:
	var copy := image.duplicate()
	if copy.get_width() == dest_w and copy.get_height() == dest_h:
		return copy
	copy.resize(maxi(1, dest_w), maxi(1, dest_h), _sample_interp())
	return copy


func _outline_image(image: Image, black: bool) -> Image:
	var src := image
	var w := src.get_width()
	var h := src.get_height()
	var out := src.duplicate()
	var ink := Color8(0, 0, 0, 255) if black else Color8(18, 22, 32, 255)
	for y in h:
		for x in w:
			if src.get_pixel(x, y).a8 != 0:
				continue
			var edge := false
			if x > 0 and src.get_pixel(x - 1, y).a8 > 0:
				edge = true
			elif x + 1 < w and src.get_pixel(x + 1, y).a8 > 0:
				edge = true
			elif y > 0 and src.get_pixel(x, y - 1).a8 > 0:
				edge = true
			elif y + 1 < h and src.get_pixel(x, y + 1).a8 > 0:
				edge = true
			if edge:
				out.set_pixel(x, y, ink)
	return out


func _posterize(image: Image) -> Image:
	var out := image.duplicate()
	var step := 64
	for y in out.get_height():
		for x in out.get_width():
			var color: Color = out.get_pixel(x, y)
			if color.a8 == 0:
				continue
			out.set_pixel(x, y, Color8(int(color.r8 / step) * step, int(color.g8 / step) * step, int(color.b8 / step) * step, color.a8))
	return out


func _scaled_sprite(image: Image, clip_w: int, clip_h: int) -> Image:
	var sig := 0
	if hard_outline:
		sig += 1
	if black_stroke:
		sig += 2
	if fixed_palette:
		sig += 4
	var key := "%d:%d:%d:%d:%d" % [image.get_instance_id(), clip_w, clip_h, sig, draw_scale]
	if _sprite_cache.has(key):
		return _sprite_cache[key]
	var piece := image
	if clip_w != image.get_width() or clip_h != image.get_height():
		piece = image.get_region(Rect2i(0, 0, clip_w, clip_h))
	if hard_outline:
		piece = _outline_image(piece, black_stroke)
	var scaled := _scale_image(piece, piece.get_width() * draw_scale, piece.get_height() * draw_scale)
	if fixed_palette:
		scaled = _posterize(scaled)
	_sprite_cache[key] = scaled
	return scaled


func _commit_sprite(image: Image, top: Vector2i, clip_h: int = -1) -> void:
	var width := image.get_width()
	var height := image.get_height() if clip_h < 0 else mini(image.get_height(), clip_h)
	if width <= 0 or height <= 0:
		return
	if _logging_actor:
		actor_ops.append({"image": image, "top": top, "w": width, "h": height})
	if draw_scale == 1:
		master.blend_rect(image, Rect2i(0, 0, width, height), top)
		return
	sprite_ops.append({"image": image, "x": top.x, "y": top.y, "w": width, "h": height})


func _scene_animates(scene: Dictionary) -> bool:
	var data: Dictionary = scene.data
	if data.has("drive_fpv") or data.has("road_perspective") or data.has("iso_battlefield"):
		return true
	if bool(data.get("wet_ground", false)):
		return true
	for item in data.get("ambient", []):
		if str(item.get("type", "")) == "effect":
			return true
	return false


func _shot_has_effects(shot: Dictionary) -> bool:
	for ev in shot.get("events", []):
		if str(ev.get("op", "")) == "effect":
			return true
	return false


func _paint_shadow_canvas(canvas: Image, op: Dictionary) -> void:
	var scale := draw_scale
	var cx := int(op.x) * scale
	var cy := int(op.y) * scale
	var shadow_w := int(op.w)
	var rx := maxi(1, int(shadow_w / 2.0)) * scale
	var ry := maxi(1, int(shadow_w / 6.0)) * scale
	var soft_realism := render_mode == "realism" and scale > 1
	if soft_realism:
		ry = mini(ry, 18)
	var rx2 := float(rx * rx)
	var ry2 := float(ry * ry)
	var color: Color = op.color
	var limit_x := canvas.get_width()
	var limit_y := canvas.get_height()
	for dy in range(-ry, ry + 1):
		for dx in range(-rx, rx + 1):
			var norm := (float(dx * dx) / rx2) + (float(dy * dy) / ry2)
			if norm > 1.0:
				continue
			var x := cx + dx
			var y := cy + dy
			if x < 0 or y < 0 or x >= limit_x or y >= limit_y:
				continue
			var alpha := color.a8
			if soft_realism:
				alpha = int(roundf(float(alpha) * clampf(1.0 - norm * norm, 0.0, 1.0)))
			if alpha <= 0:
				continue
			if alpha >= 255:
				canvas.set_pixel(x, y, Color8(color.r8, color.g8, color.b8, 255))
				continue
			var dst: Color = canvas.get_pixel(x, y)
			var inv := 255 - alpha
			canvas.set_pixel(x, y, Color8(
				int((color.r8 * alpha + dst.r8 * inv) / 255.0),
				int((color.g8 * alpha + dst.g8 * inv) / 255.0),
				int((color.b8 * alpha + dst.b8 * inv) / 255.0),
				255))


func _compose_canvas(cam: Dictionary) -> Image:
	var shot := _shot_for(frame)
	var hi_plate := _hi_bg_spec(shot)
	var use_hi := bool(hi_plate.get("ready", false))
	var cacheable := draw_scale > 1 and not paint_scene_animates and not _shot_has_effects(shot)
	var key := "%s:%d:%d:%d:%s" % [paint_scene_id, int(cam.x), int(cam.y), draw_scale, "n" if integer_scale else "l"]
	if use_hi:
		key += "|bg:" + str(hi_plate.get("path", ""))
	var canvas: Image
	if cacheable and _static_canvas != null and _static_key == key:
		canvas = _static_canvas.duplicate()
	else:
		if use_hi:
			canvas = _load_hi_bg_plate(hi_plate)
		else:
			canvas = _scale_image(master, master.get_width() * draw_scale, master.get_height() * draw_scale)
		if cacheable:
			_static_canvas = canvas.duplicate()
			_static_key = key
	for op in shadow_ops:
		_paint_shadow_canvas(canvas, op)
	for op in sprite_ops:
		if bool(op.get("canvas_ready", false)):
			var ready: Image = op.image
			canvas.blend_rect(ready, Rect2i(0, 0, ready.get_width(), ready.get_height()), Vector2i(int(op.x), int(op.y)))
			continue
		var spr := _scaled_sprite(op.image, int(op.w), int(op.h))
		canvas.blend_rect(spr, Rect2i(0, 0, spr.get_width(), spr.get_height()), Vector2i(int(op.x) * draw_scale, int(op.y) * draw_scale))
	return canvas


func _log_anchors(cam: Dictionary) -> void:
	if not anchor_log or _anchors_printed or frame != anchor_frame:
		return
	_anchors_printed = true
	print("world-canvas kind=surface logical_master=%d,%d canvas=%d,%d viewport=%d,%d scale=%d" % [
		master.get_width(), master.get_height(),
		master.get_width() * draw_scale, master.get_height() * draw_scale,
		view_w, view_h, draw_scale,
	])
	print("world-canvas kind=crop logical=%d,%d canvas=%d,%d scale=%d" % [
		int(cam.x), int(cam.y), int(cam.x) * draw_scale, int(cam.y) * draw_scale, draw_scale,
	])
	for op in shadow_ops:
		print("world-canvas kind=shadow logical=%d,%d canvas=%d,%d scale=%d" % [
			int(op.x), int(op.y), int(op.x) * draw_scale, int(op.y) * draw_scale, draw_scale,
		])
	var shown := 0
	for op in sprite_ops:
		print("world-canvas kind=sprite logical=%d,%d canvas=%d,%d scale=%d" % [
			int(op.x), int(op.y), int(op.x) * draw_scale, int(op.y) * draw_scale, draw_scale,
		])
		shown += 1
		if shown >= 8:
			break


func _nearest_half(image: Image) -> Image:
	var src := image
	if src.get_format() != Image.FORMAT_RGBA8:
		src = src.duplicate()
		src.convert(Image.FORMAT_RGBA8)
	var sw := src.get_width()
	var sh := src.get_height()
	var dw := maxi(1, int(sw / 2.0))
	var dh := maxi(1, int(sh / 2.0))
	var raw := src.get_data()
	var out := PackedByteArray()
	out.resize(dw * dh * 4)
	var src_stride := sw * 4
	for y in dh:
		var src_row := mini(y * 2, sh - 1) * src_stride
		var dst_row := y * dw * 4
		for x in dw:
			var sx := mini(x * 2, sw - 1)
			var si := src_row + sx * 4
			var di := dst_row + x * 4
			out[di] = raw[si]
			out[di + 1] = raw[si + 1]
			out[di + 2] = raw[si + 2]
			out[di + 3] = raw[si + 3]
	return Image.create_from_data(dw, dh, false, Image.FORMAT_RGBA8, out)


func _rider_feet(prop: Dictionary, x: int, y: int, flip: bool) -> Vector2i:
	var seat = prop.get("seat", null)
	if typeof(seat) == TYPE_VECTOR2I:
		var sx := int(seat.x)
		if flip:
			sx = -sx
		return Vector2i(x + sx, y - int(seat.y))
	return Vector2i(x, y - 10)


func _paint_road_perspective(spec: Dictionary) -> void:
	var view_spec := spec.duplicate()
	view_spec["aspect"] = aspect
	RoadArt.paint(master, view_spec, frame)


func _car_rect(x0: int, y0: int, x1: int, y1: int, color: Color) -> void:
	var left := clampi(x0, 0, master.get_width())
	var top := clampi(y0, 0, master.get_height())
	var right := clampi(x1, left, master.get_width())
	var bottom := clampi(y1, top, master.get_height())
	if right > left and bottom > top:
		master.fill_rect(Rect2i(left, top, right - left, bottom - top), color)


func _car_line(x0: int, y0: int, x1: int, y1: int, color: Color) -> void:
	var steps := maxi(absi(x1 - x0), absi(y1 - y0))
	for i in range(steps + 1):
		var t := float(i) / float(maxi(1, steps))
		_plot(roundi(lerpf(float(x0), float(x1), t)), roundi(lerpf(float(y0), float(y1), t)), color)


func _car_digits(value: String, x: int, y: int, color: Color) -> void:
	var glyphs := {
		"0": ["111", "101", "101", "101", "111"],
		"1": ["010", "110", "010", "010", "111"],
		"2": ["111", "001", "111", "100", "111"],
		"3": ["111", "001", "111", "001", "111"],
		"4": ["101", "101", "111", "001", "001"],
		"5": ["111", "100", "111", "001", "111"],
		"6": ["111", "100", "111", "101", "111"],
		"7": ["111", "001", "010", "010", "010"],
		"8": ["111", "101", "111", "101", "111"],
		"9": ["111", "101", "111", "001", "111"],
	}
	for digit_index in range(value.length()):
		var digit := value.substr(digit_index, 1)
		if not glyphs.has(digit):
			continue
		var rows: Array = glyphs[digit]
		for yy in range(5):
			for xx in range(3):
				if rows[yy].substr(xx, 1) == "1":
					_plot(x + digit_index * 4 + xx, y + yy, color)


func _paint_vehicle_interior(spec: Dictionary) -> void:
	var w := master.get_width()
	var h := master.get_height()
	var yaw := roundi(float(spec.get("yaw_amplitude", 0)) * sin(float(frame) * float(spec.get("yaw_rate", 0.04))))
	var gaze := clampi(roundi(float(yaw) * 0.50), -30, 30)
	# Eye sits above the left-hand steering column.  The vehicle centre and
	# passenger-side console are to the right of that eye, even when the wheel
	# itself appears nearly central in the driver's view.
	var cx := w / 2 - gaze
	var car_mid := w / 2 + 43 - roundi(float(gaze) * 1.35)
	var turn := absi(yaw)
	var side_left := yaw < 0
	var side_width := clampi(roundi(float(turn - (11 if side_left else 24)) * (1.9 if side_left else 1.25)), 0, 84)
	var shadow := Color8(15, 23, 35)
	var body := Color8(29, 41, 56)
	var trim := Color8(53, 70, 82)
	var glint := Color8(122, 156, 165)
	var warm := Color8(224, 156, 90)
	# Thin roof and angled A pillars leave the landscape visible through the glass.
	var roof_y := 119 if aspect == "landscape" else 0
	_car_rect(0, roof_y, w, roof_y + 3, Color8(49, 67, 81))
	_car_rect(0, roof_y + 3, w, roof_y + 5, Color8(89, 112, 120))
	for y in range(roof_y + 3, 222):
		var inset := roundi(float(y - roof_y) * 0.22)
		var left_pillar := 14 + roundi(float(inset) * 1.16) - roundi(float(gaze) * 1.45)
		var right_pillar := w - 5 - roundi(float(inset) * 0.55) - roundi(float(gaze) * 1.45)
		# The opened side glazing shows the street.  Only the structural posts
		# occlude it; filling the entire margin produced a false black wall.
		_car_rect(maxi(0, left_pillar - 8), y, left_pillar, y + 1, body)
		_car_rect(left_pillar, y, left_pillar + 4, y + 1, trim)
		_car_rect(right_pillar, y, mini(w, right_pillar + 8), y + 1, body)
		_car_rect(right_pillar - 3, y, right_pillar, y + 1, trim)
		if y % 7 == 0:
			_plot(left_pillar + 2, y, glint)
			_plot(right_pillar - 2, y, glint)
	# Window drops from the roof into a real side window when the driver turns.
	if side_width > 0:
		var side_x := 0 if side_left else w - side_width
		var edge_x := side_width if side_left else w - side_width
		_car_rect(side_x, 126, side_x + side_width, 129, body)
		_car_rect(side_x, 126, side_x + side_width, 127, glint)
		_car_rect(side_x, 205, side_x + side_width, 214, body)
		_car_rect(side_x, 205, side_x + side_width, 207, trim)
		_car_rect(edge_x - 5, 127, edge_x + 5, 214, shadow)
		_car_rect(edge_x - 4, 127, edge_x - 2, 208, glint)
		for y in range(133, 202, 17):
			var bead_x := side_x + 9 + (y * 13) % maxi(1, side_width - 16)
			_car_rect(bead_x, y, bead_x + 1, y + 3, Color8(143, 191, 194))
		var mirror_x := side_width - 29 if side_left else w - side_width + 3
		_car_rect(mirror_x, 169, mirror_x + 25, 187, shadow)
		_car_rect(mirror_x + 3, 172, mirror_x + 22, 183, Color8(51, 100, 122))
		_car_line(mirror_x + 5, 181, mirror_x + 18, 175, Color8(145, 184, 179))
		_car_rect(mirror_x + 10, 187, mirror_x + 14, 208, body)
		# Upholstered door below the side glazing, with thin metallic trim.
		_car_rect(side_x, 216, side_x + side_width, 238, shadow)
		_car_rect(side_x, 218, side_x + side_width, 221, trim)
		_car_rect(side_x + 5, 232, side_x + side_width - 4, 235, Color8(74, 94, 101))
		_car_rect(side_x + 11, 247, side_x + side_width - 9, 250, Color8(35, 50, 61))
		_car_rect(side_x + 11, 239, side_x + 26, 242, Color8(91, 113, 114))
		_car_rect(side_x + 14, 240, side_x + 23, 241, Color8(169, 172, 147))
		for stitch_y in range(262, 318, 7):
			_plot(side_x + side_width - 8, stitch_y, Color8(84, 98, 95))
	# Droplets sit on the glass; sparse pixels preserve the depth of the street art.
	for i in range(34):
		var rx := 18 + (i * 71 + 23) % 284
		var ry := 127 + (i * 47 + frame / 3) % 80
		if rx > 18 + roundi(float(ry - 120) * 0.22) and rx < w - 18 - roundi(float(ry - 120) * 0.22):
			_plot(rx, ry, Color8(119, 171, 183))
			if i % 3 == 0:
				_plot(rx, ry + 1, Color8(75, 112, 129))
	# A restrained wiped crescent and blade at the foot of the windshield.
	for i in range(36):
		var wipe_x := 54 + i * 3
		var wipe_y := 217 - roundi(10.0 * sin(float(i) * PI / 35.0))
		if i % 3 != 0:
			_plot(wipe_x, wipe_y, Color8(82, 120, 132))
	_car_line(103, 222, 151, 210, Color8(31, 45, 55))
	_car_line(112, 219, 153, 209, Color8(120, 143, 140))
	# Curved dashboard brow and its two bands of reflected street light.
	for x in range(0, w):
		var u := absf(float(x - cx)) / float(w / 2)
		var lip := 219 + roundi(10.0 * (1.0 - u * u))
		if side_width > 0 and ((side_left and x < side_width) or (not side_left and x >= w - side_width)):
			continue
		_car_rect(x, lip, x + 1, lip + 2, Color8(99, 128, 133))
		_car_rect(x, lip + 2, x + 1, lip + 5, trim)
		_car_rect(x, lip + 5, x + 1, h, body if (x + frame / 18) % 17 < 13 else Color8(34, 47, 61))
		if x % 23 < 9:
			_plot(x, lip + 7, Color8(57, 77, 91))
	_car_rect(0, 253, w, 256, shadow)
	_car_rect(0, 256, w, h, Color8(23, 32, 46))
	for x in range(7, w - 7, 16):
		_car_rect(x, 257, x + 9, 258, Color8(33, 49, 62))
	for x in range(7, w - 7, 9):
		_plot(x, 276, Color8(59, 70, 75))
	# Passenger-side centre stack is offset from the steering column.
	_car_rect(car_mid + 19, 238, car_mid + 66, 296, shadow)
	_car_rect(car_mid + 22, 242, car_mid + 63, 282, Color8(38, 54, 68))
	_car_rect(car_mid + 27, 247, car_mid + 58, 264, Color8(13, 43, 51))
	_car_rect(car_mid + 32, 252, car_mid + 53, 254, Color8(93, 176, 166))
	for knob_x in [car_mid + 33, car_mid + 51]:
		_car_rect(knob_x, 273, knob_x + 5, 278, Color8(122, 137, 131))
	_car_rect(car_mid + 22, 284, car_mid + 63, 286, Color8(93, 109, 111))
	# Warm reflected traffic light on the stitched dash edge.
	for x in range(24, w - 24, 6):
		if (x / 6 + frame / 12) % 5 == 0:
			_plot(x, 247, Color8(116, 91, 69))
	# Recessed centre binnacle and asymmetric vents create a recognisable cabin.
	_car_rect(cx - 65, 238, cx + 66, 296, shadow)
	_car_rect(cx - 63, 239, cx + 64, 241, Color8(74, 101, 109))
	_car_rect(cx - 60, 243, cx + 61, 291, Color8(37, 53, 68))
	for vent_x in [cx - 84, cx + 70]:
		_car_rect(vent_x, 248, vent_x + 18, 269, shadow)
		_car_rect(vent_x + 2, 250, vent_x + 16, 252, glint)
		for vy in range(254, 268, 4):
			_car_rect(vent_x + 3, vy, vent_x + 15, vy + 1, Color8(68, 91, 98))
		_car_rect(vent_x + 7, 254, vent_x + 9, 265, Color8(111, 129, 127))
	_car_rect(cx - 58, 283, cx + 59, 286, Color8(87, 107, 111))
	_car_rect(cx - 56, 286, cx + 57, 287, Color8(148, 136, 103))
	# Instrument dials: shaded bezels, luminous ticks, colored needles.
	for gauge_x in [cx - 31, cx + 31]:
		for y in range(248, 283):
			for x in range(gauge_x - 19, gauge_x + 20):
				var r := pow(float(x - gauge_x) / 19.0, 2.0) + pow(float(y - 266) / 18.0, 2.0)
				if r < 1.0:
					_plot(x, y, Color8(101, 126, 131) if r > 0.78 else (Color8(16, 28, 40) if r < 0.68 else Color8(53, 74, 84)))
		for tick in range(-3, 4):
			_car_rect(gauge_x + tick * 4 - 1, 252 + absi(tick) * 2, gauge_x + tick * 4 + 1, 254 + absi(tick) * 2, warm if tick > 1 else Color8(133, 210, 198))
		for tick_y in range(259, 273, 5):
			_car_rect(gauge_x - 15, tick_y, gauge_x - 13, tick_y + 1, Color8(148, 204, 190))
			_car_rect(gauge_x + 14, tick_y, gauge_x + 16, tick_y + 1, warm)
		_car_digits("0", gauge_x - 11, 268, Color8(151, 189, 184))
		_car_digits("4", gauge_x - 2, 257, Color8(151, 189, 184))
		_car_digits("8", gauge_x + 9, 268, Color8(198, 163, 105))
		_car_line(gauge_x, 270, gauge_x + 9, 258, Color8(242, 102, 83))
		_car_rect(gauge_x - 2, 268, gauge_x + 3, 273, Color8(174, 198, 188))
	_car_rect(cx - 10, 252, cx + 11, 279, shadow)
	_car_rect(cx - 8, 256, cx + 9, 274, Color8(17, 51, 56))
	_car_digits("68", cx - 4, 259, Color8(118, 229, 201))
	_car_rect(cx - 6, 266, cx + 7, 267, Color8(67, 118, 113))
	_car_rect(cx - 2, 271, cx + 3, 272, warm)
	# Pixel stitched leather rim, three spokes and metal hub.
	for y in range(262, 321):
		for x in range(cx - 49, cx + 50):
			var ring := pow(float(x - cx) / 48.0, 2.0) + pow(float(y - 293) / 30.0, 2.0)
			if ring > 0.73 and ring < 1.08:
				_plot(x, y, Color8(13, 20, 29) if ring > 0.96 else (Color8(99, 116, 119) if y < 278 else Color8(40, 54, 63)))
				if (x + y) % 13 == 0 and ring > 0.92:
					_plot(x, y, Color8(171, 148, 104))
				if ring > 0.78 and ring < 0.88 and (x + y * 3) % 11 < 2:
					_plot(x, y, Color8(74, 91, 96))
	_car_line(cx - 43, 280, cx - 8, 294, Color8(101, 121, 126))
	_car_line(cx + 43, 280, cx + 8, 294, Color8(101, 121, 126))
	for k in range(4):
		_car_line(cx - 41, 280 + k, cx - 8, 294 + k, shadow)
		_car_line(cx + 41, 280 + k, cx + 8, 294 + k, shadow)
	_car_rect(cx - 5, 296, cx + 6, 321, shadow)
	_car_rect(cx - 15, 286, cx + 16, 301, Color8(19, 29, 41))
	_car_rect(cx - 12, 288, cx + 13, 299, Color8(74, 91, 101))
	_car_rect(cx - 7, 290, cx + 8, 292, Color8(128, 151, 150))
	_car_rect(cx - 3, 294, cx + 4, 296, warm)
	_car_rect(cx - 38, 276, cx - 30, 278, Color8(102, 113, 109))
	_car_rect(cx + 31, 276, cx + 39, 278, Color8(102, 113, 109))
	_car_rect(cx - 31, 278, cx - 27, 279, warm)
	_car_rect(cx + 27, 278, cx + 31, 279, Color8(102, 179, 160))

# Grade only the scenery so silhouettes remain legible against busy night plates.
func _night_backdrop(shot: Dictionary, actors: Dictionary) -> void:
	var style := str(shot.get("atmosphere", ""))
	if style == "" or draw_scale != 1:
		return
	var wet := style == "rain_neon"
	var size := master.get_size()
	var local := frame - int(shot.start_frame)
	var dim := 112 if wet else 82
	if shot.get("tension") == "threat":
		dim = 155 + roundi(42.0 * exp(-float(local) / 5.0))
	elif wet and frame % 157 in [0, 1, 5]:
		dim += 30
	var veil := Image.create_empty(size.x, size.y, false, Image.FORMAT_RGBA8)
	veil.fill(Color8(7, 14, 42, dim))
	for k in range(6):
		var width := maxi(1, roundi(size.x * 0.032))
		var tint := Color8(4, 10, 30, mini(228, dim + (6-k)*9))
		for edge in [k*width, size.x-(k+1)*width]:
			veil.fill_rect(Rect2i(edge, 0, width, size.y), tint)
	master.blend_rect(veil, Rect2i(Vector2i.ZERO, size), Vector2i.ZERO)
	if not wet:
		return
	# Ripples are anchored in world space and keep running across camera cuts.
	for k in range(38):
		var age := (frame + k*7) % 19
		if age > 9:
			continue
		var n := k*997 + floori(float(frame+k*7)/19.0)*113
		var x := posmod(n*53, size.x)
		var y := size.y - 1 - posmod(n*37, 35)
		var w := 1 + floori(age*0.42)
		var tint := Color8(88, 111, 154).lerp(Color8(18, 24, 47), age/10.0)
		master.fill_rect(Rect2i(x-w, y, w*2, 1), tint)
	for actor in actors.values():
		if actor.get("action", "") not in ["run", "walk", "dash"]:
			continue
		var t := frame % 8
		for side in [-1, 1]:
			_plot(int(actor.x)+side*(3+t), int(actor.y)-roundi(0.28*t*(8-t)), Color8(151,183,214))

func _paint_world(scene: Dictionary, states: Dictionary, actors: Dictionary, prop_items: Array, cam: Dictionary = {}, anim_frame: int = -1, shot: Dictionary = {}) -> void:
	paint_scene_id = str(shot.get("scene_id", ""))
	paint_scene_animates = _scene_animates(scene)
	_ensure_master(scene)
	master.fill(Color8(12, 14, 22, 255))
	var bg: Image = scene.bg
	var hi_plate := _hi_bg_spec(shot)
	if draw_scale <= 1 and bool(hi_plate.get("ready", false)):
		_blit_cover(_load_hi_bg_plate(hi_plate))
	else:
		_blit_cover(bg)
	var parallax: Array = scene.get("parallax", [])
	var cam_x := int(cam.get("x", 0))
	for p_layer in parallax:
		var p_img: Image = p_layer.image
		var shift_x := roundi(float(cam_x) * (1.0 - float(p_layer.factor)))
		master.blend_rect(p_img, Rect2i(0, 0, p_img.get_width(), p_img.get_height()), Vector2i(shift_x, int(p_layer.y)))
	if scene.data.has("drive_fpv") or shot.has("drive_fpv") or (render_mode == "realism" and _shot_requests_chase(shot, scene)):
		var fpv_spec: Dictionary = {}
		if scene.data.has("drive_fpv") and scene.data.drive_fpv is Dictionary:
			fpv_spec = scene.data.drive_fpv.duplicate()
		if shot.has("drive_fpv") and shot.drive_fpv is Dictionary:
			for k in shot.drive_fpv:
				fpv_spec[k] = shot.drive_fpv[k]
		var vid := str(fpv_spec.get("vehicle_id", ""))
		var vpack := _prepare_vehicle(vid) if vid != "" else {}
		var painted_native := false
		if render_mode == "realism":
			painted_native = _paint_native_drive(shot, fpv_spec, vpack)
		if not painted_native and scene.data.has("drive_fpv"):
			var tpack := _prepare_traffic()
			var paint_pack := vpack
			if render_mode == "realism" and bool(vpack.get("hands_hi_ready", false)):
				# The hi sheet already contains the rim and both hands. Leave the
				# low-res wheel strips out. Do not paint a solid ellipse over the photo.
				paint_pack = vpack.duplicate()
				paint_pack["wheel_hands_rot_sheet"] = null
				paint_pack["hands_rot_sheet"] = null
				paint_pack["wheel_rot_sheet"] = null
				paint_pack["wheel_sheet"] = null
			if fpv_spec.has("camera_height_m"):
				if paint_pack == vpack:
					paint_pack = vpack.duplicate()
				paint_pack["camera_height_m"] = float(fpv_spec["camera_height_m"])
			_drive_fx().paint(master, fpv_spec, frame, aspect, paint_pack, tpack)
			if str(fpv_spec.get("mode", "")) == "car_fpv":
				_overlay_hi_hands(vpack)
	elif scene.data.has("iso_battlefield"):
		if shot.has("settlement_start") and aspect=="landscape":
			if town_assets.is_empty():
				town_assets = {"town":_load_image(library.path_join("scenes/iso_wasteland_stronghold/oasis.png"),true),
					"walkers":_load_image(library.path_join("characters/apoc_survivor_v3/sheet.png"),true),
					"humvee":_prepare_iso_units().humvee}
			Settlement.paint(master,frame-int(shot.settlement_start),town_assets)
		else:
			IsoBattlefield.paint(master, scene.data.iso_battlefield, frame, _prepare_iso_units())
	elif scene.data.has("road_perspective"):
		_paint_road_perspective(scene.data.road_perspective)
		if scene.data.has("vehicle_interior"):
			_paint_vehicle_interior(scene.data.vehicle_interior)
	var layers: Dictionary = scene.layers
	for target in states:
		if not layers.has(target):
			continue
		var values: Dictionary = layers[target]
		var name := str(states[target])
		if not values.has(name) or values[name] == null:
			continue
		var layer: Dictionary = values[name]
		var image: Image = layer.image
		master.blend_rect(image, Rect2i(0, 0, image.get_width(), image.get_height()), Vector2i(int(layer.x), int(layer.y)))
	_night_backdrop(shot, actors)
	if draw_scale == 1:
		EnvironmentFX.background(master, shot, frame)
	var draw_list: Array = []
	var order := 0
	for actor_id in actors:
		var sample: Dictionary = actors[actor_id]
		draw_list.append({"kind": "actor", "id": actor_id, "x": int(sample.x), "y": int(sample.y), "ord": order})
		order += 1
	for item in prop_items:
		if str(item.holder) != "" or not (item.at is Array):
			continue
		var pid_g := _prop_id(str(item.id))
		var sort_y := int(item.at[1]) - (1 if pid_g.ends_with("_side") else 0)
		draw_list.append({
			"kind": "prop", "item": item, "prop_id": pid_g,
			"x": int(item.at[0]), "y": int(item.at[1]), "sort_y": sort_y, "ord": order,
		})
		order += 1
	var data: Dictionary = scene.data
	for ambient in data.get("ambient", []):
		if str(ambient.get("type", "")) != "prop":
			continue
		var lane := str(ambient.get("lane", "mid"))
		draw_list.append({
			"kind": "prop",
			"item": {"state": str(ambient.get("state", "default")), "state_frame": 0},
			"prop_id": str(ambient.get("prop_id", "")),
			"x": int(ambient.get("x", 0)),
			"y": _lane_y(data, lane),
			"ord": order,
		})
		order += 1
	if not (bool(hi_plate.get("ready", false)) and bool(hi_plate.get("skip_occluders", false))):
		for occ in scene.occluders:
			draw_list.append({"kind": "occluder", "occ": occ, "x": int(occ.x), "y": int(occ.base_y), "ord": order})
			order += 1
	draw_list.sort_custom(_ysort)
	for entry in draw_list:
		var kind := str(entry.kind)
		if kind == "actor":
			_logging_actor = true
			_draw_actor(scene, actors[str(entry.id)], str(entry.id), prop_items, anim_frame, shot)
			_logging_actor = false
		elif kind == "prop":
			if bool(entry.item.get("mounted", false)):
				continue
			_draw_ground_prop(scene, entry)
		elif kind == "occluder":
			var occ_image: Image = entry.occ.image
			_commit_sprite(occ_image, Vector2i(int(entry.occ.x), int(entry.occ.y)))
	var fg_bg_spec := _hi_bg_spec(shot)
	if scene.fg != null and not (bool(fg_bg_spec.get("ready", false)) and bool(fg_bg_spec.get("skip_occluders", false))):
		if draw_scale == 1:
			_blend_cover(scene.fg)
		else:
			_commit_sprite(scene.fg, Vector2i.ZERO)
	var overlay_id := str(shot.get("fpv_overlay", scene.data.get("actor_fpv", "")))
	if overlay_id != "":
		var ov_prop := _prepare_prop(overlay_id)
		var ov_img := _prop_image(ov_prop, "default", 0)
		var bob_y := clampi(roundi(sin(float(frame) * 0.24) * 2.0), 0, 4)
		var ox := clampi(int(cam.get("x", 0)), 0, maxi(0, master.get_width() - ov_img.get_width()))
		var oy := clampi(int(cam.get("y", 0)) + bob_y, 0, maxi(0, master.get_height() - ov_img.get_height()))
		_commit_sprite(ov_img, Vector2i(ox, oy))

func _ysort(a, b) -> bool:
	var ay := int(a.get("sort_y", a.y))
	var by := int(b.get("sort_y", b.y))
	if ay != by:
		return ay < by
	if int(a.x) != int(b.x):
		return int(a.x) < int(b.x)
	return int(a.ord) < int(b.ord)

func _lane_y(data: Dictionary, lane: String) -> int:
	var lanes: Dictionary = data.get("lanes", {})
	if lanes.has(lane):
		return int(lanes[lane])
	match lane:
		"far":
			return 204
		"near":
			return 240
		_:
			return 222

func _draw_actor(scene: Dictionary, sample: Dictionary, actor_id: String, prop_items: Array, anim_frame: int = -1, shot: Dictionary = {}) -> void:
	var char_id := _char_id(actor_id)
	if char_id == "":
		return
	var actor := _prepare_character(char_id)
	var action := _resolve_action(actor, str(sample.action))
	var dir_name := str(sample.get("dir", "front"))
	if dir_name != "front" and dir_name != "side" and dir_name != "back":
		dir_name = "front"
	var divisor := int(sample.get("scale", 1))
	if bool(shot.get("map_scale_applied", false)) and aspect == "landscape":
		divisor = 4 if shot.has("settlement_start") else 3
	elif divisor != 2:
		divisor = 1
	var riding := false
	var side_vehicle := false
	var sill_clip_px := 0
	var planted := Vector2i(int(sample.x), int(sample.y))
	var saddle: bool = false
	var cur_frame := anim_frame if anim_frame >= 0 else frame
	var local := maxi(0, cur_frame - int(sample.start))
	var track_span := maxi(1, int(sample.get("end", int(sample.start) + 1)) - int(sample.start))
	var track_prog := clampf(float(local) / float(track_span), 0.0, 1.0)
	for item in prop_items:
		if bool(item.get("mounted", false)) and str(item.holder) == actor_id:
			riding = true
			var pid := _prop_id(str(item.id))
			var st := str(item.get("state", "default"))
			var mx := int(sample.x)
			var my := int(sample.y)
			if pid.ends_with("_side"):
				side_vehicle = true
				var park = item.get("park_at", null)
				if park is Array and park.size() >= 2:
					mx = int(park[0])
					my = int(park[1])
			var mount := _draw_mount(scene, item, mx, my, dir_name, int(sample.facing))
			if side_vehicle:
				if action == "car_enter":
					# Keep playing real multi-frame car_enter; apply lower door-sill occlusion on second half
					# as the actor ducks through the open doorway into the driver seat.
					if track_prog >= 0.52:
						sill_clip_px = int(round(lerpf(14.0, 30.0, (track_prog - 0.52) / 0.48)))
					if render_mode == "realism":
						_note_door_cover(pid, mx, my, int(sample.y), int(actor.get("height_px", actor.foot.y)))
					planted = Vector2i(int(sample.x), int(sample.y))
					saddle = false
					break
				if st == "occupied" or st == "headlights_on":
					return
				planted = Vector2i(int(sample.x), int(sample.y))
				saddle = false
			else:
				planted = mount.point
				saddle = mount.saddle
			break
	if action == "car_exit" and not side_vehicle:
		# Stepping out through open side doorway: lower legs emerge from behind door sill during first 45%.
		if track_prog < 0.45:
			sill_clip_px = int(round(lerpf(28.0, 10.0, track_prog / 0.45)))
	if render_mode == "realism" and action == "car_exit" and side_vehicle and track_prog < 0.45:
		sill_clip_px = int(round(lerpf(28.0, 10.0, track_prog / 0.45)))
	if riding and not side_vehicle and actor.frames.has("ride"):
		action = "ride"
	var gore: Dictionary = sample.get("gore", {})
	if not gore.is_empty() and actor.frames.has(str(gore.get("pose", ""))):
		action = str(gore.get("pose"))
	var hop := int(sample.get("hop", 0))
	if hop != 0 and not riding:
		planted.y -= roundi(float(hop) * 4.0 * track_prog * (1.0 - track_prog))
	var spec: Dictionary = actor.actions.get(action, {})
	var index := _anim_index(roundi(float(local) * float(sample.get("rate", 1.0))) + int(sample.get("anim_offset", 0)), spec)
	if not gore.is_empty():
		index = clampi(int(gore.get("pose_index", 0)), 0, maxi(0, int(spec.get("frames", 1)) - 1))
	var facing := int(sample.facing)
	if facing == 0:
		facing = 1
	var directions: Dictionary = spec.get("directions", {})
	var flip_side := facing < 0 and (dir_name == "side" or directions.is_empty())
	var held_prop_id := _baked_prop_id(actor, actor_id, prop_items, action, dir_name, index)
	var image := _actor_image(actor, action, index, dir_name, flip_side, scene.tint, held_prop_id)
	var flash_mode := 0 if shot.is_empty() else JuiceFX.flash_mode(shot, actor_id, frame)
	if flash_mode != 0:
		image = _flashed(image, flash_mode)
	var foot: Vector2i = actor.foot
	var cell: Vector2i = actor.cell
	var anchor_x := foot.x if not flip_side else cell.x - 1 - foot.x
	var anchor_y := foot.y
	var wounds: Array = sample.get("wounds", [])
	if not wounds.is_empty():
		image = _with_wounds(image, wounds, anchor_x, -1 if flip_side else 1)
	if divisor > 1:
		image = _unit_sprite(image, divisor)
		anchor_x = int(anchor_x / float(divisor))
		anchor_y = int(anchor_y / float(divisor))
	var view: Dictionary = directions.get(dir_name, {})
	var saddles: Array = view.get("saddle", [])
	if saddle and not saddles.is_empty():
		var contact: Array = saddles[mini(index, saddles.size() - 1)]
		var contact_x := int(contact[0])
		if flip_side:
			contact_x = cell.x - 1 - contact_x
		anchor_x = floori(float(contact_x) / divisor)
		anchor_y = floori(float(contact[1]) / divisor)
	var top := planted - Vector2i(anchor_x, anchor_y)
	if not gore.is_empty():
		_draw_gore(image, top, Vector2i(anchor_x, anchor_y), gore, local + int(gore.get("elapsed", 0)), int(sample.y), int(int(actor.get("height_px", foot.y)) / divisor), -1 if flip_side else 1)
		return
	var lights := _active_point_lights(scene, shot)
	var bias := _nearest_light_bias(top, image.get_size(), lights)
	image = _shade_actor_point_light(image, bias)
	var shadow_w := int(actor.shadow_w)
	if divisor > 1:
		shadow_w = int(shadow_w / float(divisor))
	var shadow_dx := 0
	if not bias.is_empty():
		shadow_dx = int(bias.get("shadow_dx", 0))
	if shadow_w > 0 and not riding:
		_shadow(int(sample.x) + shadow_dx, int(sample.y), shadow_w, scene.shadow)
	if bool(scene.data.get("wet_ground", false)) and not riding:
		_paint_wet_reflection(image, top, int(sample.y))
	var ghosts := int(sample.get("ghost", 0))
	var ghost_vx := float(sample.get("vx", 0.0))
	if ghosts > 0 and divisor == 1 and absf(ghost_vx) >= 5.0:
		# Only show where a fast actor has actually been. Long dashes used to
		# stack three bright copies on the same clamped pixel.
		var max_offset := mini(22, roundi(float(sample.get("travelled", 0.0))))
		var last_offset := 999
		for k in range(mini(ghosts, 3), 0, -1):
			var raw_dx := roundi(ghost_vx * float(k) * 0.85)
			var ghost_dx := clampi(raw_dx, -max_offset, max_offset)
			if abs(ghost_dx - last_offset) < 4 or ghost_dx == 0:
				continue
			last_offset = ghost_dx
			_commit_sprite(_ghosted(image, k), top - Vector2i(ghost_dx, 0))
	var keep_ratio := 1.0
	if sill_clip_px > 0 and image.get_height() > 0:
		keep_ratio = float(image.get_height() - sill_clip_px) / float(image.get_height())
	var pose_name := ""
	if action == "door_open" or action == "car_enter" or action == "car_exit":
		pose_name = action
		keep_ratio = 1.0
	elif render_mode == "realism" and (action == "look_around" or action == "head_turn"):
		pose_name = _head_turn_plate()
	var used_hi := render_mode == "realism" and divisor == 1 and _commit_hi_body(actor, actor_id, dir_name, flip_side, int(sample.x), int(sample.y), keep_ratio, action, pose_name, local, cur_frame)
	if not used_hi:
		if sill_clip_px > 0:
			var clip_h := maxi(1, image.get_height() - sill_clip_px)
			_commit_sprite(image, top, clip_h)
		else:
			_commit_sprite(image, top)
	if not _door_cover.is_empty():
		var cover_prop := _prepare_prop(str(_door_cover.get("prop_id", "")))
		_cover_door_over_torso(cover_prop, int(_door_cover.get("x", 0)), int(_door_cover.get("y", 0)))
	var variants: Dictionary = actor.get("variant_frames", {})
	var hand := _hand_point(spec, dir_name, index, cell.x, flip_side)
	var focus := top + Vector2i(image.get_width() / 2, image.get_height() / 2)
	if hand.x >= 0 and hand.y >= 0:
		var hx := hand.x
		var hy := hand.y
		if divisor > 1:
			hx = int(float(hx) / float(divisor))
			hy = int(float(hy) / float(divisor))
		focus = top + Vector2i(hx, hy)
	for item in prop_items:
		if str(item.get("holder", "")) != actor_id or bool(item.get("mounted", false)):
			continue
		if bool(item.get("pocket", false)) or bool(item.get("hidden", false)):
			continue
		var pid := _prop_id(str(item.get("id", "")))
		if pid == "":
			continue
		var prop := _prepare_prop(pid)
		if _burst_finished(prop, item):
			continue
		var natural := _is_natural_weapon(actor, pid)
		var kind_name := str(_weapon_spec(pid).get("kind", ""))
		if held_prop_id == pid and variants.has(pid):
			prop_centers[str(item.get("id", ""))] = _variant_prop_center(view, index, cell.x, flip_side, top, focus, divisor)
			_log_held(actor_id, item, pid, action, dir_name, index, "baked_variant", "baked", natural, kind_name, pid, {})
			continue
		if natural:
			prop_centers[str(item.get("id", ""))] = focus
			_log_held(actor_id, item, pid, action, dir_name, index, "natural_weapon", "natural", true, kind_name, held_prop_id, {})
			continue
		var grip_class := str(prop.get("grip_class", ""))
		var vname := ""
		if grip_class != "":
			vname = "grip_" + grip_class
		var anchor: Array = []
		if vname != "" and held_prop_id == vname:
			anchor = _measured_grip_anchor(actor, vname, action, dir_name, index)
		if vname != "" and held_prop_id == vname and variants.has(vname) and _grip_variant_covers(actor, vname, action) and anchor.size() >= 2:
			var gx := int(anchor[0])
			var gy := int(anchor[1])
			if flip_side:
				gx = cell.x - 1 - gx
			if divisor > 1:
				gx = int(float(gx) / float(divisor))
				gy = int(float(gy) / float(divisor))
			var grip_world := top + Vector2i(gx, gy)
			var grip_local := Vector2i(gx, gy)
			var placed := _composite_posed_prop(item, prop, grip_world, divisor, flip_side, image, grip_local, top)
			_log_held(actor_id, item, pid, action, dir_name, index, "posed_grip", "measured", natural, kind_name, vname, placed)
			continue
		_log_held(actor_id, item, pid, action, dir_name, index, "unposed_pocketed", "none", natural, kind_name, held_prop_id, {"warning": "prop_unposed"})


func _flashed(image: Image, mode: int) -> Image:
	# A struck figure: 1 is its whole shape in white, 2 the figure flushed red.
	var key := "f%d|%d" % [image.get_instance_id(), mode]
	if _flash_cache.has(key):
		return _flash_cache[key]
	var out: Image = image.duplicate()
	for fy in out.get_height():
		for fx in out.get_width():
			var c: Color = out.get_pixel(fx, fy)
			if c.a8 == 0:
				continue
			if mode == 1:
				out.set_pixel(fx, fy, Color8(255, 252, 236, 255))
			else:
				out.set_pixel(fx, fy, Color8(mini(255, c.r8 + 110), int(c.g8 * 0.45), int(c.b8 * 0.45), 255))
	_flash_cache[key] = out
	return out

func _ghosted(image: Image, k: int) -> Image:
	# Retain the costume palette so the trail reads as movement, not a second actor.
	var key := "h%d|%d" % [image.get_instance_id(), k]
	if _flash_cache.has(key):
		return _flash_cache[key]
	var out: Image = image.duplicate()
	var alpha := clampi(72 - (k - 1) * 23, 20, 145)
	for gy in out.get_height():
		for gx in out.get_width():
			var c: Color = out.get_pixel(gx, gy)
			if c.a8 > 0:
				out.set_pixel(gx, gy, Color8(c.r8, c.g8, c.b8, roundi(c.a * alpha)))
	_flash_cache[key] = out
	return out

func _paint_impact_frame(cam: Dictionary, local: int) -> void:
	# The instant a decisive blow lands, drawn as an animator's impact frame: everything but the
	# figures goes to one flat tone and the figures to its opposite, flipping frame by frame.
	# Effects are painted after this, so blood and sparks keep their colour on top of it.
	var dark := Color8(10, 10, 14, 255)
	var light := Color8(250, 248, 240, 255)
	var ground := dark if local % 2 == 0 else light
	var figure := light if local % 2 == 0 else dark
	var view := Rect2i(int(cam.x), int(cam.y), int(cam.w), int(cam.h)).intersection(Rect2i(0, 0, master.get_width(), master.get_height()))
	if not view.has_area():
		return
	master.fill_rect(view, ground)
	for op in actor_ops:
		var image: Image = op.image
		var key := "s%d|%d" % [image.get_instance_id(), local % 2]
		if not _flash_cache.has(key):
			var shape: Image = image.duplicate()
			for sy in shape.get_height():
				for sx in shape.get_width():
					if shape.get_pixel(sx, sy).a8 > 0:
						shape.set_pixel(sx, sy, figure)
			_flash_cache[key] = shape
		var cut: Image = _flash_cache[key]
		var top: Vector2i = op.top
		master.blend_rect(cut, Rect2i(0, 0, mini(cut.get_width(), int(op.w)), mini(cut.get_height(), int(op.h))), top)

func _shifted_region(region: Image, by: Vector2i) -> Image:
	# The region moved by `by` pixels, with the row or column that the move brought to the edge
	# drawn out over the gap behind it.
	var w := region.get_width()
	var h := region.get_height()
	var moved := Image.create_empty(w, h, false, Image.FORMAT_RGBA8)
	moved.blit_rect(region, Rect2i(0, 0, w, h), by)
	if by.y < 0:
		for k in range(-by.y):
			moved.blit_rect(region, Rect2i(0, h - 1, w, 1), Vector2i(by.x, h + by.y + k))
	elif by.y > 0:
		for k in range(by.y):
			moved.blit_rect(region, Rect2i(0, 0, w, 1), Vector2i(by.x, k))
	if by.x < 0:
		var last := moved.get_region(Rect2i(w + by.x - 1, 0, 1, h))
		for k in range(-by.x):
			moved.blit_rect(last, Rect2i(0, 0, 1, h), Vector2i(w + by.x + k, 0))
	elif by.x > 0:
		var first := moved.get_region(Rect2i(by.x, 0, 1, h))
		for k in range(by.x):
			moved.blit_rect(first, Rect2i(0, 0, 1, h), Vector2i(k, 0))
	return moved

func _resolve_action(actor: Dictionary, action: String) -> String:
	if actor.frames.has(action):
		return action
	if actor.frames.has("idle"):
		return "idle"
	var names: Array = actor.frames.keys()
	return str(names[0]) if not names.is_empty() else action

func _anim_index(local: int, spec: Dictionary) -> int:
	var count := maxi(1, int(spec.get("frames", 1)))
	var speed := float(spec.get("fps", 1))
	var tick := int(float(local) * speed / 24.0)
	if bool(spec.get("loop", false)):
		return posmod(tick, count)
	return mini(tick, count - 1)

func _with_wounds(image: Image, wounds: Array, anchor_x: int, forward: int) -> Image:
	# Blood where the body was hit: a dark patch with a run below it, laid over the sprite's own
	# pixels so it stays on the body in whatever pose the frame shows.
	var key := "%d|%s|%d" % [image.get_instance_id(), ",".join(PackedStringArray(wounds)), forward]
	if _wound_cache.has(key):
		return _wound_cache[key]
	var out: Image = image.duplicate()
	var w := out.get_width()
	var h := out.get_height()
	var top := -1
	var bottom := -1
	for y in h:
		for x in w:
			if out.get_pixel(x, y).a8 > 0:
				if top < 0:
					top = y
				bottom = y
				break
	if top >= 0:
		var tall := bottom - top + 1
		for wound in wounds:
			var share := 0.33
			var lead := 2
			match str(wound):
				"head":
					share = 0.08
					lead = 1
				"arm", "shoulder":
					share = 0.27
					lead = 4
				"belly":
					share = 0.45
				"leg":
					share = 0.72
					lead = 1
			var row := top + roundi(float(tall) * share)
			var cx := -1
			for step in range(0, 14):
				for side in [1, -1]:
					var x: int = anchor_x + forward * lead + side * step
					if x >= 0 and x < w and out.get_pixel(x, row).a8 > 0:
						cx = x
						break
				if cx >= 0:
					break
			if cx < 0:
				continue
			# A dark hole, wet red around it, and a run down the cloth below.
			for mark in [[0, 0, 0], [1, 0, 0], [0, 1, 0], [-1, 0, 1], [1, 1, 1], [0, -1, 1], [2, 0, 2], [0, 2, 1], [0, 3, 0], [0, 4, 1], [1, 2, 2]]:
				var px: int = cx + int(mark[0])
				var py: int = row + int(mark[1])
				if px < 0 or py < 0 or px >= w or py >= h or out.get_pixel(px, py).a8 == 0:
					continue
				var shade: Color = JuiceFX.BLOOD_DARK
				if int(mark[2]) == 1:
					shade = JuiceFX.BLOOD
				elif int(mark[2]) == 2:
					shade = JuiceFX.BLOOD_BRIGHT
				out.set_pixel(px, py, shade)
	_wound_cache[key] = out
	return out

func _turned(image: Image, pivot: Vector2i, deg: float) -> Dictionary:
	# The image turned about a point in it (positive tips its top towards +x): {image, origin},
	# origin being where the pivot is in the new image.
	var key := "%d|%d|%d|%d" % [image.get_instance_id(), pivot.x, pivot.y, roundi(deg * 10.0)]
	if _gore_cache.has(key):
		return _gore_cache[key]
	var w := image.get_width()
	var h := image.get_height()
	var reach := 0
	for corner in [Vector2i(0, 0), Vector2i(w, 0), Vector2i(0, h), Vector2i(w, h)]:
		reach = maxi(reach, ceili(Vector2(corner - pivot).length()))
	var size := reach * 2 + 1
	var out := Image.create_empty(size, size, false, Image.FORMAT_RGBA8)
	var co := cos(deg_to_rad(deg))
	var si := sin(deg_to_rad(deg))
	for oy in size:
		var dy := float(oy - reach)
		for ox in size:
			var dx := float(ox - reach)
			var sx := roundi(co * dx + si * dy) + pivot.x
			var sy := roundi(co * dy - si * dx) + pivot.y
			if sx < 0 or sy < 0 or sx >= w or sy >= h:
				continue
			var color := image.get_pixel(sx, sy)
			if color.a8 > 0:
				out.set_pixel(ox, oy, color)
	var result := {"image": out, "origin": Vector2i(reach, reach)}
	if absf(absf(deg) - 90.0) < 0.01:
		_gore_cache[key] = result      # the pose the body stays in
	return result

func _quarter_turned(image: Image, quarters: int) -> Image:
	if quarters == 0:
		return image
	var key := "q%d|%d" % [image.get_instance_id(), quarters]
	if not _gore_cache.has(key):
		var out: Image = image.duplicate()
		for _n in quarters:
			out.rotate_90(CLOCKWISE)
		_gore_cache[key] = out
	return _gore_cache[key]

func _gore_parts(image: Image, anchor: Vector2i, cut: String, forward: int, body_h: int) -> Dictionary:
	# One sprite cell split along a cut: what is cut off ("piece", at "piece_at" in the cell), the
	# rest of the body, and where on the body the wound is.
	var key := "g%d|%s|%d" % [image.get_instance_id(), cut, forward]
	if _gore_cache.has(key):
		return _gore_cache[key]
	var w := image.get_width()
	var h := image.get_height()
	var axis := anchor.x + forward * 2
	var from_y := 0
	var to_y := anchor.y - roundi(float(body_h) * 0.50)
	var wound := Vector2i(anchor.x, to_y)
	var head_x := axis
	if cut == "head":
		# The crown is the first row, going down, that is as wide as a head (a plume or a spike on
		# a helmet is thinner). The neck is the narrowest row a head's height below it.
		var widths := PackedInt32Array()
		var crown := -1
		for y in h:
			var width := 0
			for x in range(maxi(0, axis - 12), mini(w, axis + 13)):
				if image.get_pixel(x, y).a8 > 0:
					width += 1
			widths.append(width)
			if crown < 0 and width >= 6:
				crown = y
		crown = maxi(0, crown)
		var head_tall := maxi(8, roundi(float(body_h) * 0.15))
		var best := 999
		to_y = mini(h - 1, crown + head_tall)
		for y in range(crown + head_tall - 4, mini(h, crown + head_tall + 5)):
			if widths[y] > 0 and widths[y] <= best:
				best = widths[y]
				to_y = y
		var sum := 0
		var count := 0
		for y in range(maxi(0, to_y - 8), maxi(1, to_y - 1)):
			for x in range(maxi(0, axis - 12), mini(w, axis + 13)):
				if image.get_pixel(x, y).a8 > 0:
					sum += x
					count += 1
		if count > 0:
			head_x = roundi(float(sum) / float(count))
		wound = Vector2i(head_x, to_y)
	elif cut == "arm":
		from_y = anchor.y - roundi(float(body_h) * 0.82)
		to_y = anchor.y - roundi(float(body_h) * 0.40)
		wound = Vector2i(anchor.x + forward * 9, anchor.y - roundi(float(body_h) * 0.66))
	elif cut == "none":
		# Nothing is cut off: the body goes over whole (a sheet with no fall drawn).
		to_y = 0
		wound = Vector2i(anchor.x, anchor.y - roundi(float(body_h) * 0.62))
	var body: Image = image.duplicate()
	var piece := Image.create_empty(w, h, false, Image.FORMAT_RGBA8)
	var clear := Color(0, 0, 0, 0)
	var box := Rect2i()
	for y in range(maxi(0, from_y), clampi(to_y, 0, h)):
		for x in w:
			var color := image.get_pixel(x, y)
			if color.a8 == 0:
				continue
			if cut == "head" and absi(x - head_x) > 10:
				continue
			if cut == "arm" and (x - anchor.x) * forward < 9:
				continue
			piece.set_pixel(x, y, color)
			body.set_pixel(x, y, clear)
			box = Rect2i(x, y, 1, 1) if not box.has_area() else box.merge(Rect2i(x, y, 1, 1))
	var result := {"body": body, "wound": wound, "piece": null, "piece_at": Vector2i.ZERO}
	if box.has_area():
		result["piece"] = piece.get_region(box)
		result["piece_at"] = box.position
	_gore_cache[key] = result
	return result

func _draw_gore(image: Image, top: Vector2i, anchor: Vector2i, gore: Dictionary, t: int, ground_y: int, body_h: int, forward: int) -> void:
	# A body cut apart: {"cut": "head" | "arm" | "waist" | "none", "dir": the way the blow travelled,
	# "pose"/"pose_index": the sprite frame the body was in, "elapsed": frames since the cut when
	# this track began}. The cell is frozen and split. What was cut off flies clear, tumbles and
	# comes to rest; the body stands a moment and falls over as one piece; blood spurts from the
	# wound and pools where the body ends up. Nothing here needs art of its own.
	var cut := str(gore.get("cut", "head"))
	var dir := 1 if int(gore.get("dir", 1)) >= 0 else -1
	var parts := _gore_parts(image, anchor, cut, forward, body_h)
	var body: Image = parts.body
	var wound: Vector2i = parts.wound
	var hold := 12 if cut == "waist" else 6
	var fall := 14
	# "fall": the way the body goes over, when that is not the way the blow travelled.
	var tip := 1 if int(gore.get("fall", dir)) >= 0 else -1
	if cut == "waist":
		tip = -tip
	var u := clampf(float(t - hold) / float(fall), 0.0, 1.0)
	# Turned about the edge of the feet on the side it falls to, so it ends lying on the ground.
	var pivot := Vector2i(clampi(anchor.x + tip * 7, 0, image.get_width() - 1), anchor.y)
	var wound_at := top + wound
	if u <= 0.0:
		_commit_sprite(body, top)
	else:
		var deg := 90.0 * u * u * float(tip)
		var turned := _turned(body, pivot, deg)
		var origin: Vector2i = turned.origin
		_commit_sprite(turned.image, top + pivot - origin)
		var arm := Vector2(wound - pivot)
		var co := cos(deg_to_rad(deg))
		var si := sin(deg_to_rad(deg))
		wound_at = top + pivot + Vector2i(roundi(arm.x * co - arm.y * si), roundi(arm.x * si + arm.y * co))
	var piece = parts.piece
	if piece != null:
		var piece_at: Vector2i = parts.piece_at
		var start := Vector2(top + piece_at)
		var vx := float(dir) * (2.3 if cut == "head" else (1.7 if cut == "arm" else 0.8))
		var vy := -3.3 if cut == "head" else (-2.4 if cut == "arm" else -0.4)
		var gravity := 0.42
		var drop := maxf(0.0, float(ground_y - piece.get_height()) - start.y)
		var landing := (-vy + sqrt(vy * vy + 2.0 * gravity * drop)) / gravity
		var air := minf(float(t), landing)
		var centre := start + Vector2(vx * air, vy * air + 0.5 * gravity * air * air) + Vector2(piece.get_size()) / 2.0
		var quarters := int(air / 3.0)
		if cut == "waist":
			quarters = 1 if float(t) >= landing else 0
		if float(t) > landing and cut == "head":
			var roll := minf(float(t) - landing, 8.0)
			centre.x += float(dir) * roll * 0.9
			quarters += int(roll / 4.0)
		var shown := _quarter_turned(piece, posmod(quarters * dir, 4))
		var at := Vector2i(roundi(centre.x - shown.get_width() / 2.0), roundi(centre.y - shown.get_height() / 2.0))
		if float(t) >= landing:
			at.y = ground_y - shown.get_height()
			for dx in range(-2, shown.get_width() + 2):
				_blend(at.x + dx, ground_y, JuiceFX.BLOOD_DARK)
		_commit_sprite(shown, at)
	if t < 36:
		for j in range(13):
			var age := t - j * 2
			if age < 0 or age > 16:
				continue
			var roll_n := _mix(j * 97 + 5)
			var bx := wound_at.x + roundi((float((roll_n % 7) - 3) * 0.35 + float(dir) * 0.4) * float(age))
			var by := wound_at.y + roundi(-(1.8 + float((roll_n >> 4) % 5) * 0.5) * float(age) + 0.3 * float(age * age))
			if by < ground_y:
				_blend(bx, by, JuiceFX.BLOOD_BRIGHT if j % 2 == 0 else JuiceFX.BLOOD)
				_blend(bx, by + 1, JuiceFX.BLOOD)
	if t > hold + fall:
		var width := mini(28, 4 + (t - hold - fall) / 2)
		for dx in range(-width / 2, width / 2 + 1):
			_blend(wound_at.x + dx, ground_y, JuiceFX.BLOOD)
			if absi(dx) < width / 3:
				_blend(wound_at.x + dx, ground_y + 1, JuiceFX.BLOOD_DARK)
				_blend(wound_at.x + dx, ground_y - 1, JuiceFX.BLOOD_DARK)

func _draw_mount(scene: Dictionary, item: Dictionary, x: int, y: int, dir_name: String, facing: int) -> Dictionary:
	var prop_id := _prop_id(str(item.id))
	if prop_id == "":
		return {"point": Vector2i(x, y - 10), "saddle": false}
	var prop := _prepare_prop(prop_id)
	var item_state := str(item.get("state", "default"))
	var state := item_state if prop.frames.has(item_state) else (dir_name if prop.frames.has(dir_name) else "default")
	var image := _prop_image(prop, state, int(item.get("state_frame", 0)))
	var foot: Vector2i = prop.foot
	var cell: Vector2i = prop.cell
	var flip := dir_name == "side" and facing < 0 and not prop_id.ends_with("_side")
	if flip:
		image = image.duplicate()
		image.flip_x()
	var anchor_x := cell.x - 1 - foot.x if flip else foot.x
	if int(prop.shadow_w) > 0:
		_shadow(x, y, int(prop.shadow_w), scene.shadow)
	var drew_hi := false
	if render_mode == "realism":
		drew_hi = _commit_hi_prop(prop_id, item_state, x, y, flip)
		if not drew_hi and state != item_state:
			drew_hi = _commit_hi_prop(prop_id, state, x, y, flip)
	if not drew_hi:
		_commit_sprite(image, Vector2i(x - anchor_x, y - foot.y))
	if str(prop.seat_space) == "cell" and prop.seat is Vector2i:
		var seat: Vector2i = prop.seat
		var seat_x := seat.x if dir_name == "side" else foot.x
		if flip:
			seat_x = cell.x - 1 - seat_x
		var rise := seat.y
		if render_mode == "realism":
			rise = foot.y - seat.y
			if rise < 1:
				rise = seat.y
		return {"point": Vector2i(x - anchor_x + seat_x, y - rise), "saddle": true}
	return {"point": _rider_feet(prop, x, y, flip), "saddle": false}

func _baked_prop_id(actor: Dictionary, actor_id: String, prop_items: Array, action: String, dir_name: String = "", frame_index: int = -1) -> String:
	# Held blade variants (knife, claw, sword, and the other blade kinds) come from weapons.json.
	var variants: Dictionary = actor.get("variant_frames", {})
	var found: Array = []
	for item in prop_items:
		if str(item.get("holder", "")) != actor_id or bool(item.get("mounted", false)):
			continue
		if bool(item.get("pocket", false)) or bool(item.get("hidden", false)):
			continue
		var pid := _prop_id(str(item.get("id", "")))
		if pid != "" and variants.has(pid):
			found.append(pid)
	# Carry sheets include the arms and the object as a single drawing.
	var carry: Dictionary = actor.get("carry_actions", {})
	for pid in found:
		if action in carry.get(pid, []) and _variant_frames_have(actor, str(pid), action):
			return str(pid)
	if _is_combat_action(action):
		for pid in found:
			var name := str(pid)
			var natural := _is_natural_weapon(actor, name)
			if not natural and not _is_melee_weapon(name):
				continue
			if not _variant_frames_have(actor, name, action):
				continue
			if natural or _variant_action_allows(actor, name, action):
				return name
	if _is_gun_action(action):
		for pid in found:
			var name := str(pid)
			if _weapon_type(name) != "gun":
				continue
			if _variant_frames_have(actor, name, action) and _variant_action_allows(actor, name, action):
				return name
	if not variants.is_empty():
		var grip_variant := _active_grip_variant(actor, actor_id, prop_items, action, dir_name, frame_index)
		if grip_variant != "":
			return grip_variant
	return ""


func _is_combat_action(action: String) -> bool:
	match action:
		"slash", "aim", "parry", "draw_weapon", "dodge_back", "idle", "hit", "stagger", "die":
			return true
		_:
			return false


func _is_gun_action(action: String) -> bool:
	return action == "aim" or action == "aim_rifle" or action == "shoot_rifle" or action == "shoot"


func _variant_frames_have(actor: Dictionary, variant: String, action: String) -> bool:
	var variants: Dictionary = actor.get("variant_frames", {})
	if not variants.has(variant):
		return false
	var frames = variants[variant]
	return frames is Dictionary and frames.has(action)


func _action_listed(acts, action: String) -> bool:
	if not (acts is Array) or acts.is_empty():
		return true
	for entry in acts:
		if str(entry) == action:
			return true
	return false


func _variant_action_allows(actor: Dictionary, pid: String, action: String) -> bool:
	var table = actor.get("variant_actions", {})
	if not (table is Dictionary) or table.is_empty():
		return true
	if not table.has(pid):
		return false
	return _action_listed(table[pid], action)


func _grip_variant_covers(actor: Dictionary, variant: String, action: String) -> bool:
	if not _variant_frames_have(actor, variant, action):
		return false
	var table = actor.get("variant_actions", {})
	if table is Dictionary and table.has(variant):
		return _action_listed(table[variant], action)
	return true


func _measured_grip_anchor(actor: Dictionary, variant: String, action: String, dir_name: String, frame_index: int) -> Array:
	# grip_anchors[variant][action][dir][frame] is [gx, gy] or null.
	if variant == "" or dir_name == "" or frame_index < 0:
		return []
	var anchors = actor.get("grip_anchors", {})
	if not (anchors is Dictionary) or not anchors.has(variant):
		return []
	var by_action = anchors[variant]
	if not (by_action is Dictionary) or not by_action.has(action):
		return []
	var by_dir = by_action[action]
	if not (by_dir is Dictionary) or not by_dir.has(dir_name):
		return []
	var frames = by_dir[dir_name]
	if not (frames is Array) or frame_index >= frames.size():
		return []
	var pair = frames[frame_index]
	if not (pair is Array) or pair.size() < 2:
		return []
	if pair[0] == null or pair[1] == null:
		return []
	return [int(pair[0]), int(pair[1])]


func _active_grip_variant(actor: Dictionary, actor_id: String, prop_items: Array, action: String, dir_name: String = "", frame_index: int = -1) -> String:
	var variants: Dictionary = actor.get("variant_frames", {})
	if variants.is_empty():
		return ""
	for item in prop_items:
		if str(item.get("holder", "")) != actor_id or bool(item.get("mounted", false)):
			continue
		if bool(item.get("pocket", false)) or bool(item.get("hidden", false)):
			continue
		var pid := _prop_id(str(item.get("id", "")))
		if pid == "":
			continue
		var prop := _prepare_prop(pid)
		var grip_class := str(prop.get("grip_class", ""))
		if grip_class == "":
			continue
		var vname := "grip_" + grip_class
		if not variants.has(vname) or not _grip_variant_covers(actor, vname, action):
			continue
		if _measured_grip_anchor(actor, vname, action, dir_name, frame_index).is_empty():
			continue
		return vname
	return ""


func _find_weapons_json() -> String:
	var dirs: Array = []
	if library != "":
		var cursor := library.replace("\\", "/")
		# The copied library is output/screenplays/<film>/pixel_library, four folders
		# under godot_pixel, where weapons.json lives. Walk far enough to reach it.
		for _step in range(8):
			dirs.append(cursor)
			var parent := cursor.get_base_dir()
			if parent == "" or parent == cursor:
				break
			cursor = parent
	if stage_dir != "":
		dirs.append(stage_dir.replace("\\", "/"))
	var res := ProjectSettings.globalize_path("res://").replace("\\", "/")
	dirs.append(res)
	var res_parent := res.get_base_dir()
	if res_parent != "":
		dirs.append(res_parent)
	for dir in dirs:
		var path := str(dir).path_join("weapons.json").replace("\\", "/")
		if FileAccess.file_exists(path):
			return path
	return ""


func _load_weapons() -> void:
	if _weapons_ready:
		return
	_weapons_ready = true
	var path := _find_weapons_json()
	if path == "":
		print("weapons.json not found; held-prop kinds unavailable")
		return
	var data := _read_json(path)
	var kinds = data.get("kinds", {})
	if kinds is Dictionary:
		weapon_kinds = kinds
	var listed = data.get("match", [])
	if listed is Array:
		weapon_match = listed
	var named = data.get("weapons", {})
	if named is Dictionary:
		weapon_named = named
	weapon_fallback = str(data.get("fallback", "sword"))
	_weapon_regex.clear()
	_weapon_cache.clear()
	for entry in weapon_match:
		if not (entry is Array) or entry.size() < 2:
			continue
		var pattern := str(entry[0])
		var kind := str(entry[1])
		var rx := RegEx.new()
		if rx.compile(pattern) != OK:
			continue
		_weapon_regex.append({"rx": rx, "kind": kind})


func _match_weapon_kind(prop_id: String) -> String:
	for entry in _weapon_regex:
		var rx = entry.get("rx", null)
		if rx == null:
			continue
		if rx.search(prop_id) != null:
			return str(entry.get("kind", ""))
	return ""


func _weapon_override(prop_id: String) -> Dictionary:
	if prop_id != "" and props.has(prop_id):
		var cached = props[prop_id].get("weapon_meta", {})
		if cached is Dictionary:
			return cached
	if prop_id == "" or library == "":
		return {}
	var meta_path := library.path_join("props").path_join(prop_id).path_join("prop.json").replace("\\", "/")
	if not FileAccess.file_exists(meta_path):
		return {}
	var data := _read_json(meta_path)
	var raw = data.get("weapon", null)
	if raw is Dictionary:
		return raw
	if raw is String and str(raw) != "":
		return {"kind": str(raw)}
	return {}


func _weapon_spec(prop_id: String) -> Dictionary:
	if _weapon_cache.has(prop_id):
		return _weapon_cache[prop_id]
	var own := _weapon_override(prop_id)
	var kind := str(own.get("kind", ""))
	if kind == "":
		kind = _match_weapon_kind(prop_id)
	var spec := {"kind": "", "type": "", "natural": false}
	if kind != "" and weapon_kinds.has(kind):
		var raw_kind = weapon_kinds[kind]
		if raw_kind is Dictionary:
			spec = raw_kind.duplicate()
			for key in own:
				if str(key) == "kind":
					continue
				spec[key] = own[key]
			var named = weapon_named.get(prop_id, null)
			if named is Dictionary:
				for key in named:
					if str(key) == "kind":
						continue
					spec[key] = named[key]
			spec["kind"] = kind
			spec["natural"] = bool(spec.get("natural", false))
	_weapon_cache[prop_id] = spec
	return spec


func _weapon_type(prop_id: String) -> String:
	return str(_weapon_spec(prop_id).get("type", ""))


func _is_melee_weapon(prop_id: String) -> bool:
	var spec := _weapon_spec(prop_id)
	var kind := str(spec.get("kind", ""))
	if kind == "":
		return false
	if str(spec.get("type", "")) == "blade":
		return true
	return kind == "knife" or kind == "claw" or kind == "sword" or kind == "club" or kind == "polearm" or kind == "peachwood" or kind == "fist"


func _is_natural_weapon(actor: Dictionary, prop_id: String) -> bool:
	var listed: Array = actor.get("natural_weapons", [])
	for entry in listed:
		if str(entry) == prop_id:
			return true
	return bool(_weapon_spec(prop_id).get("natural", false))


func _held_log_dir() -> String:
	# Each movie job has a private Godot project, even when stages share a folder.
	if FileAccess.file_exists("res://isolated_held_log"):
		return ProjectSettings.globalize_path("res://")
	var args := OS.get_cmdline_args()
	var i := 0
	while i < args.size():
		var arg := str(args[i])
		if arg == "--write-movie" and i + 1 < args.size():
			var movie := str(args[i + 1]).replace("\\", "/")
			var folder := movie.get_base_dir()
			return folder if folder != "" else "."
		if arg.begins_with("--write-movie="):
			var inline := arg.substr(14).replace("\\", "/")
			var inline_folder := inline.get_base_dir()
			return inline_folder if inline_folder != "" else "."
		i += 1
	if stage_dir != "":
		return stage_dir.replace("\\", "/")
	return ""


func _span_end(start_frame: int) -> int:
	var args := OS.get_cmdline_args()
	var i := 0
	while i < args.size():
		if str(args[i]) == "--quit-after" and i + 1 < args.size():
			return mini(total_frames, start_frame + maxi(1, int(args[i + 1])))
		i += 1
	return total_frames


func _open_held_log() -> void:
	if _held_log != null:
		return
	var dir := _held_log_dir()
	if dir == "":
		if not _held_log_reported:
			_held_log_reported = true
			print("held-props log has no output directory")
		return
	var path := dir.path_join("held_props.jsonl").replace("\\", "/")
	var kept: Array = []
	if FileAccess.file_exists(path):
		var reader := FileAccess.open(path, FileAccess.READ)
		if reader != null:
			while not reader.eof_reached():
				var line := reader.get_line()
				if line == "":
					continue
				var parsed = JSON.parse_string(line)
				if parsed is Dictionary and _held_span_end > _held_span_start:
					var fr := int(parsed.get("frame", -999999))
					if fr >= _held_span_start and fr < _held_span_end:
						continue
				kept.append(line)
			reader.close()
	_held_log = FileAccess.open(path, FileAccess.WRITE)
	if _held_log == null:
		if not _held_log_reported:
			_held_log_reported = true
			print("held-props log unavailable " + path)
		return
	for line in kept:
		_held_log.store_line(str(line))
	_held_log.flush()
	print("held-props ", path)


func _flush_held_records() -> void:
	if _held_records.is_empty():
		return
	_open_held_log()
	if _held_log == null:
		_held_records.clear()
		return
	for rec in _held_records:
		_held_log.store_line(JSON.stringify(rec))
	_held_log.flush()
	_held_records.clear()


func _log_held(actor_id: String, item: Dictionary, prop_id: String, action: String, dir_name: String, anim_index: int, mode: String, grip_source: String, natural: bool, kind_name: String, variant: String, extra: Dictionary) -> void:
	var rec := {
		"frame": frame,
		"actor_id": actor_id,
		"instance_id": str(item.get("id", "")),
		"prop_id": prop_id,
		"action": action,
		"dir": dir_name,
		"anim_index": anim_index,
		"mode": mode,
		"grip_source": grip_source,
		"natural": natural,
		"kind": kind_name,
		"variant": variant,
		"warning": str(extra.get("warning", "")),
	}
	if extra.has("grip_world"):
		rec["grip_world"] = extra["grip_world"]
	if extra.has("prop_bbox"):
		rec["prop_bbox"] = extra["prop_bbox"]
	if extra.has("hand_bbox"):
		rec["hand_bbox"] = extra["hand_bbox"]
	if extra.has("overlap_px"):
		rec["overlap_px"] = int(extra["overlap_px"])
	_held_records.append(rec)


func _rect_overlap_px(a: Rect2i, b: Rect2i) -> int:
	var hit := a.intersection(b)
	if hit.size.x <= 0 or hit.size.y <= 0:
		return 0
	return hit.size.x * hit.size.y


func _finger_wrap_span(prop_id: String) -> Vector2i:
	# Knuckle patch in actor pixels. A barrel or blade handle is wider than a phone.
	if prop_id == "flashlight" or _weapon_type(prop_id) == "blade":
		return Vector2i(4, 3)
	if prop_id == "phone_handset":
		return Vector2i(3, 2)
	return Vector2i(3, 3)


func _wrap_fist_over_handle(actor_image: Image, grip_local: Vector2i, actor_top: Vector2i, prop_image: Image, prop_top: Vector2i, prop_id: String) -> void:
	# Paste the actor's own opaque fist pixels over the handle so the prop is gripped, not balanced on the palm.
	if actor_image == null or prop_image == null:
		return
	var span := _finger_wrap_span(prop_id)
	var x0 := grip_local.x - int(span.x / 2)
	var y0 := grip_local.y - int(span.y / 2)
	var wrap := Image.create_empty(span.x, span.y, false, Image.FORMAT_RGBA8)
	var wrote := false
	for dy in range(span.y):
		for dx in range(span.x):
			var ax := x0 + dx
			var ay := y0 + dy
			if ax < 0 or ay < 0 or ax >= actor_image.get_width() or ay >= actor_image.get_height():
				continue
			var hand: Color = actor_image.get_pixel(ax, ay)
			if hand.a8 == 0:
				continue
			var px := actor_top.x + ax - prop_top.x
			var py := actor_top.y + ay - prop_top.y
			if px < 0 or py < 0 or px >= prop_image.get_width() or py >= prop_image.get_height():
				continue
			if prop_image.get_pixel(px, py).a8 == 0:
				continue
			wrap.set_pixel(dx, dy, hand)
			wrote = true
	if wrote:
		_commit_sprite(wrap, Vector2i(actor_top.x + x0, actor_top.y + y0))


func _composite_posed_prop(item: Dictionary, prop: Dictionary, grip_world: Vector2i, divisor: int, flip_side: bool, actor_image: Image = null, grip_local: Vector2i = Vector2i.ZERO, actor_top: Vector2i = Vector2i.ZERO) -> Dictionary:
	var prop_id := str(prop.get("id", ""))
	var image := _prop_image(prop, str(item.get("state", "default")), int(item.get("state_frame", 0)))
	var anchor := prop.get("grip", prop.foot) as Vector2i
	if flip_side:
		image = image.duplicate()
		image.flip_x()
		anchor = Vector2i(image.get_width() - 1 - anchor.x, anchor.y)
	var limit := int(prop.get("hold_max_px", 0))
	var scaled: Array = _scale_handheld(image, anchor, prop_id, limit)
	image = scaled[0]
	anchor = Vector2i(int(scaled[1].x), int(scaled[1].y))
	if divisor > 1:
		image = _unit_sprite(image, divisor)
		anchor = Vector2i(int(float(anchor.x) / float(divisor)), int(float(anchor.y) / float(divisor)))
	anchor.x = clampi(anchor.x, 0, image.get_width() - 1)
	anchor.y = clampi(anchor.y, 0, image.get_height() - 1)
	var prop_top := grip_world - anchor
	prop_centers[str(item.get("id", ""))] = prop_top + image.get_size() / 2
	_commit_sprite(image, prop_top)
	_wrap_fist_over_handle(actor_image, grip_local, actor_top, image, prop_top, prop_id)
	if prop_id == "flashlight" and str(item.get("state", "")) == "on" and draw_scale == 1 and divisor == 1:
		var lamp_x := prop_top.x if flip_side else prop_top.x + image.get_width() - 1
		_paint_flashlight_cone(Vector2i(lamp_x, prop_top.y + anchor.y), -1 if flip_side else 1)
	var prop_box := Rect2i(prop_top.x, prop_top.y, image.get_width(), image.get_height())
	var hand_box := Rect2i(grip_world.x - 3, grip_world.y - 3, 6, 6)
	return {
		"grip_world": [grip_world.x, grip_world.y],
		"prop_bbox": [prop_box.position.x, prop_box.position.y, prop_box.size.x, prop_box.size.y],
		"hand_bbox": [hand_box.position.x, hand_box.position.y, hand_box.size.x, hand_box.size.y],
		"overlap_px": _rect_overlap_px(prop_box, hand_box),
	}


func _variant_prop_center(view: Dictionary, index: int, cell_w: int, flip_side: bool, top: Vector2i, hand_world: Vector2i, divisor: int) -> Vector2i:
	var muzzles = view.get("muzzle", [])
	if muzzles is Array and muzzles.size() > 0:
		var pair = muzzles[mini(index, muzzles.size() - 1)]
		if pair is Array and pair.size() >= 2:
			var mx := int(pair[0])
			var my := int(pair[1])
			if flip_side:
				mx = cell_w - 1 - mx
			if divisor > 1:
				mx = int(float(mx) / float(divisor))
				my = int(float(my) / float(divisor))
			return top + Vector2i(mx, my)
	return hand_world


func _actor_image(actor: Dictionary, action: String, index: int, dir_name: String, flip_side: bool, tint: Color, held_prop_id: String = "") -> Image:
	var source: Dictionary = actor.frames
	if held_prop_id != "":
		var variants: Dictionary = actor.get("variant_frames", {})
		if variants.has(held_prop_id):
			var vframes: Dictionary = variants[held_prop_id]
			if vframes.has(action):
				source = vframes
	if not source.has(action):
		source = actor.frames
	var table: Dictionary = source[action]
	var cells: Array = table[dir_name] if table.has(dir_name) else table["front"]
	var idx := clampi(index, 0, cells.size() - 1)
	var base: Image = cells[idx].flip if flip_side else cells[idx].image
	if tint.r8 == 255 and tint.g8 == 255 and tint.b8 == 255:
		return base
	var key := "%s|%s|%s|%s|%d|%d|%d%d%d" % [actor.id, held_prop_id, action, dir_name, idx, int(flip_side), tint.r8, tint.g8, tint.b8]
	if tint_cache.has(key):
		return tint_cache[key]
	var tinted: Image = base.duplicate()
	for y in tinted.get_height():
		for x in tinted.get_width():
			var color: Color = tinted.get_pixel(x, y)
			if color.a8 == 0:
				continue
			tinted.set_pixel(x, y, Color8(int(color.r8 * tint.r8 / 255.0), int(color.g8 * tint.g8 / 255.0), int(color.b8 * tint.b8 / 255.0), color.a8))
	tint_cache[key] = tinted
	return tinted

func _hand_point(spec: Dictionary, dir_name: String, index: int, cell_w: int, flipped: bool) -> Vector2i:
	var directions: Dictionary = spec.get("directions", {})
	var view: Dictionary = directions.get(dir_name, {})
	var hands = view.get("hand", spec.get("hand"))
	if hands is Array and hands.size() > 0:
		var pair = hands[mini(index, hands.size() - 1)]
		if pair is Array and pair.size() >= 2 and pair[0] != null and pair[1] != null:
			var hx := int(pair[0])
			var hy := int(pair[1])
			if flipped:
				hx = cell_w - 1 - hx
			return Vector2i(hx, hy)
	return Vector2i(-1, -1)

func _everyday_handheld(prop_id: String) -> bool:
	return prop_id in ["phone_handset", "flashlight", "talisman_paper", "luopan"]


func _scale_handheld(image: Image, foot: Vector2i, prop_id: String, limit_override: int = -1) -> Array:
	# `foot` here is the anchor that must stay put (the prop grip, or the foot).
	# hold_max_px is the longest side a handheld may occupy. Everyday fallbacks stay
	# inside a hand: 10px for a handset, 16px for a lamp, compass, or talisman.
	var limit := limit_override
	if limit < 0:
		limit = 0
		if prop_id == "phone_handset":
			limit = 10
		elif _everyday_handheld(prop_id):
			limit = 16
	if limit <= 0:
		return [image, foot]
	var longest := maxi(image.get_width(), image.get_height())
	if longest <= limit:
		return [image, foot]
	var scale := float(limit) / float(longest)
	var dw := maxi(1, int(round(float(image.get_width()) * scale)))
	var dh := maxi(1, int(round(float(image.get_height()) * scale)))
	var out := image.duplicate()
	out.resize(dw, dh, Image.INTERPOLATE_NEAREST)
	var fx := clampi(int(round(float(foot.x) * float(dw) / float(maxi(1, image.get_width())))), 0, dw - 1)
	var fy := clampi(int(round(float(foot.y) * float(dh) / float(maxi(1, image.get_height())))), 0, dh - 1)
	return [out, Vector2i(fx, fy)]


func _paint_flashlight_cone(origin: Vector2i, direction: int) -> void:
	# A warm tactical cone in front of a lamp that is on, blended over the street.
	var reach := 58
	var dir := -1 if direction < 0 else 1
	for d in range(2, reach + 1):
		var x := origin.x + dir * d
		var spread := 1 + int(float(d) * 0.22)
		var fade := 0.30 * pow(1.0 - float(d) / float(reach), 1.25)
		for dy in range(-spread, spread + 1):
			var edge := 1.0 - float(absi(dy)) / float(spread + 1)
			var amount := fade * edge
			if amount <= 0.02:
				continue
			_blend(x, origin.y + dy, Color(1.0, 0.84, 0.48, amount))


func _burst_finished(prop: Dictionary, item: Dictionary) -> bool:
	# One-shot bursts (talisman_burst, explosion_pack) must not freeze on the last cel.
	var prop_id := str(prop.get("id", ""))
	var ephemeral := bool(item.get("ephemeral", false)) or bool(prop.get("ephemeral", false))
	if prop_id == "talisman_burst" or prop_id == "explosion_pack" or str(prop.get("role", "")) == "effect":
		ephemeral = true
	var spec: Dictionary = prop.states.get(str(item.get("state", "default")), {})
	if not ephemeral and prop.states.size() == 1 and spec is Dictionary:
		if not bool(spec.get("loop", false)) and int(spec.get("frames", 1)) > 1 and int((prop.cell as Vector2i).y) >= 48:
			ephemeral = true
	if not ephemeral or spec.is_empty():
		return false
	if bool(spec.get("loop", false)):
		return false
	var count := maxi(1, int(spec.get("frames", 1)))
	if count <= 1 and prop_id != "talisman_burst" and prop_id != "explosion_pack":
		return false
	var speed := float(spec.get("fps", 1))
	var local := maxi(0, frame - int(item.get("state_frame", 0)))
	var tick := int(float(local) * speed / 24.0)
	return tick >= count



func _draw_ground_prop(scene: Dictionary, entry: Dictionary) -> void:
	var prop_id := str(entry.prop_id)
	if prop_id == "":
		return
	var prop := _prepare_prop(prop_id)
	var item: Dictionary = entry.item
	if bool(item.get("hidden", false)) or bool(item.get("pocket", false)):
		return
	var show_frame := int(item.get("show_frame", -1))
	if show_frame >= 0 and frame < show_frame:
		return
	if _burst_finished(prop, item):
		return
	var state_name := str(item.get("state", "default"))
	var image := _prop_image(prop, state_name, int(item.get("state_frame", 0)), item)
	var foot: Vector2i = prop.foot
	var top := Vector2i(int(entry.x) - foot.x, int(entry.y) - foot.y)
	if item.has("id") and str(item.id) != "":
		prop_centers[str(item.id)] = top + image.get_size() / 2
	# Airborne props (a talisman in flight, a burst at chest height) cast no shadow on the asphalt.
	if int(prop.shadow_w) > 0 and not bool(item.get("airborne", false)):
		_shadow(int(entry.x), int(entry.y), int(prop.shadow_w), scene.shadow)
	if not _commit_hi_prop(prop_id, state_name, int(entry.x), int(entry.y), false):
		_commit_sprite(image, top)
	var state_spec = prop.states.get(state_name, {})
	if draw_scale == 1 and state_spec is Dictionary and state_spec.get("beam", null) is Dictionary:
		_paint_beam(int(entry.x), int(entry.y), state_spec.beam)


func _paint_beam(foot_x: int, ground_y: int, beam: Dictionary) -> void:
	# Headlights are light, not an object: a faint wedge from the lamp down to the road and the
	# lit strip of road beyond it, blended over whatever is there. `from` is the lamp relative
	# to the prop's foot.
	var origin: Array = beam.get("from", [0, -30])
	var dir := -1 if int(beam.get("dir", -1)) < 0 else 1
	var reach := maxi(8, int(beam.get("reach", 150)))
	var strength := clampf(float(beam.get("alpha", 0.3)), 0.0, 1.0)
	var tint := Color.from_string(str(beam.get("color", "#fff0c8")), Color(1.0, 0.94, 0.78))
	var lamp_x := foot_x + int(origin[0])
	var lamp_y := ground_y + int(origin[1])
	var mw := master.get_width()
	var mh := master.get_height()
	for d in range(1, reach + 1):
		var x := lamp_x + dir * d
		if x < 0 or x >= mw:
			continue
		var fade := pow(1.0 - float(d) / float(reach), 1.4)
		var top := lamp_y - 1 - int(float(d) * 0.04)
		var bottom := mini(ground_y - 2, lamp_y + 2 + int(float(d) * 0.8))
		var span := maxf(1.0, float(bottom - top))
		# The pool on the road starts where the wedge lands and is a few pixels deep, soft above and below.
		var landed := clampf(float(d - 24) / 16.0, 0.0, 1.0)
		for y in range(top, ground_y + 9):
			if y < 0 or y >= mh:
				continue
			var amount := 0.0
			if y <= bottom:
				amount = strength * fade * 0.5 * (0.3 + 0.7 * float(y - top) / span)   # dust in the air
			var off := float(y - ground_y - 1) / 4.5
			amount = maxf(amount, strength * fade * 1.5 * landed * exp(-off * off))   # the road catches the light
			if amount <= 0.004:
				continue
			var p := master.get_pixel(x, y)
			master.set_pixel(x, y, Color(lerpf(p.r, tint.r, amount), lerpf(p.g, tint.g, amount), lerpf(p.b, tint.b, amount), p.a))

func _prop_image(prop: Dictionary, state: String, state_frame: int, item: Dictionary = {}) -> Image:
	var name := state if prop.frames.has(state) else ""
	if name == "" and prop.frames.has("default"):
		name = "default"
	if name == "":
		var names: Array = prop.frames.keys()
		name = str(names[0]) if not names.is_empty() else ""
	if name == "" or not prop.frames.has(name):
		return Image.create_empty(1, 1, false, Image.FORMAT_RGBA8)
	var spec: Dictionary = prop.states.get(name, {})
	# A rolling state (roll_px: ground covered per frame of the wheels' turn): the frame is how far
	# the prop has rolled, so the tyres hold the road at any speed and stand still when it does.
	# Above `fast.from_px` a frame, the state's blurred set is shown instead.
	var roll := float(spec.get("roll_px", 0.0))
	if roll > 0.0 and item.has("rolled"):
		var fast = spec.get("fast", null)
		if fast is Dictionary and prop.frames.has(str(fast.get("state", ""))) and absf(float(item.get("vx", 0.0))) >= float(fast.get("from_px", 1e9)):
			name = str(fast.state)
		var turn: Array = prop.frames[name]
		return turn[posmod(int(floor(absf(float(item.rolled)) / roll)), turn.size())]
	var list: Array = prop.frames[name]
	var index := clampi(_anim_index(maxi(0, frame - state_frame), spec), 0, list.size() - 1)
	return list[index]

func _shadow(cx: int, cy: int, shadow_w: int, color: Color) -> void:
	if draw_scale != 1:
		shadow_ops.append({"x": cx, "y": cy, "w": shadow_w, "color": color})
		return
	var rx := maxi(1, int(shadow_w / 2.0))
	var ry := maxi(1, int(shadow_w / 6.0))
	var rx2 := rx * rx
	var ry2 := ry * ry
	for dy in range(-ry, ry + 1):
		for dx in range(-rx, rx + 1):
			if dx * dx * ry2 + dy * dy * rx2 <= rx2 * ry2:
				_blend(cx + dx, cy + dy, color)

func _blend(x: int, y: int, color: Color) -> void:
	if x < 0 or y < 0 or x >= master.get_width() or y >= master.get_height():
		return
	var alpha := color.a8
	if alpha <= 0:
		return
	if alpha >= 255:
		master.set_pixel(x, y, Color8(color.r8, color.g8, color.b8, 255))
		return
	var dst := master.get_pixel(x, y)
	var inv := 255 - alpha
	master.set_pixel(x, y, Color8(
		int((color.r8 * alpha + dst.r8 * inv) / 255.0),
		int((color.g8 * alpha + dst.g8 * inv) / 255.0),
		int((color.b8 * alpha + dst.b8 * inv) / 255.0),
		255))

func _camera(shot: Dictionary, actors: Dictionary) -> Dictionary:
	var cameras: Dictionary = shot.get("camera", {})
	var spec: Dictionary = cameras.get(aspect, {})
	# "fit": the whole scene is shown at once, scaled down into the frame instead of cropped.
	# A map 640x360 is too wide for the 320x180 window, so a window on it can only ever
	# show half the city. A fitted view shrinks the picture until all of it is in frame.
	if bool(spec.get("fit", false)):
		return _fitted_camera(spec)
	var zoom := int(spec.get("zoom", 1))
	if zoom != 2 and zoom != 4:
		zoom = 1
	var win_w := int(float(logical_w) / float(zoom))
	var win_h := int(float(logical_h) / float(zoom))
	var x := int(spec.get("x", 0))
	var y := int(spec.get("y", 0))
	if spec.has("pan_to") and spec.pan_to is Array and spec.pan_to.size() >= 2:
		var pan_origin: Array = spec.get("pan_from", [x, y])
		var pan_dest: Array = spec.pan_to
		var sf := int(shot.get("start_frame", 0))
		var ef := int(shot.get("end_frame", sf + 1))
		var pt := clampf(float(frame - sf) / float(maxi(1, ef - sf - 1)), 0.0, 1.0)
		x = roundi(lerpf(float(pan_origin[0]), float(pan_dest[0]), pt))
		y = roundi(lerpf(float(pan_origin[1]), float(pan_dest[1]), pt))
	var prop_id := str(spec.get("prop_focus", ""))
	if prop_centers.has(prop_id):
		var center: Vector2i = prop_centers[prop_id]
		var offset: Array = spec.get("focus_offset", [0, 0])
		x = center.x - (win_w >> 1) + int(offset[0])
		y = center.y - (win_h >> 1) + int(offset[1])
	elif spec.has("follow") and actors.has(str(spec.follow)):
		var actor: Dictionary = actors[str(spec.follow)]
		if spec.has("follow_from"):
			var origin: Array = spec.follow_from
			x += int(actor.x) - int(origin[0])
			y += int(actor.y) - int(origin[1])
		else:
			x = roundi(float(actor.x) - float(win_w) / 2.0)
	x = clampi(x, 0, maxi(0, master.get_width() - win_w))
	y = clampi(y, 0, maxi(0, master.get_height() - win_h))
	# Held poses on a still plate used to sit under the frozen-shot threshold.
	# Three logical pixels of sway stay readable and keep the upper frame moving.
	if render_mode == "realism":
		var sway := roundi(sin(float(frame) * 0.17) * 3.0)
		x = clampi(x + sway, 0, maxi(0, master.get_width() - win_w))
	# A decisive blow: the wide camera jumps in on where it lands for as long as it is held.
	var punch := JuiceFX.punch_in(shot, frame)
	if zoom == 1 and punch.size() >= 2:
		zoom = 2
		win_w = int(float(logical_w) / 2.0)
		win_h = int(float(logical_h) / 2.0)
		x = clampi(int(punch[0]) - (win_w >> 1), 0, maxi(0, master.get_width() - win_w))
		y = clampi(int(punch[1]) - (win_h >> 1), 0, maxi(0, master.get_height() - win_h))
	# A head-and-shoulders cut starts on the first actual frontal sprite.
	var insert: Dictionary = spec.get("face_insert", {})
	if not insert.is_empty():
		var elapsed := frame - int(shot.start_frame) - int(insert.offset)
		if elapsed >= 0 and elapsed < int(insert.frames):
			zoom = 4
			win_w = logical_w >> 2
			win_h = logical_h >> 2
			x = clampi(int(insert.center[0]) - (win_w >> 1), 0, maxi(0, master.get_width() - win_w))
			y = clampi(int(insert.center[1]) - (win_h >> 1), 0, maxi(0, master.get_height() - win_h))
	return {"x": x, "y": y, "w": win_w, "h": win_h, "zoom": zoom}

# A frame taken off the scene: the picture is scaled until it fills the frame, and the window
# on the scene it shows is what the shot moves.
#
# "fit_zoom" is how much closer the frame is than the whole scene: 1.0 is the entire scene
# in frame (a map that fits), 2.0 is half the scene, magnified to fill the frame (a still
# picture taken of one place). "fit_pan" is the point of the scene the frame is centred on,
# in scene pixels, and the shot may move it.
func _fitted_camera(spec: Dictionary) -> Dictionary:
	var mw := master.get_width()
	var mh := master.get_height()
	if mw <= 0 or mh <= 0:
		return {"x": 0, "y": 0, "w": logical_w, "h": logical_h, "zoom": 1}
	var u := 0.0
	if spec.has("pan_to") and spec.pan_to is Array and spec.pan_to.size() >= 2:
		var here := _shot_for(frame)
		var sf := int(here.get("start_frame", 0))
		var ef := int(here.get("end_frame", sf + 1))
		u = clampf(float(frame - sf) / float(maxi(1, ef - sf - 1)), 0.0, 1.0)
	# The scale at which the whole scene fits in the frame: the scene's own pixels per
	# view pixel. At a zoom of 1 the frame holds the entire map.
	var fit_scale := minf(float(logical_w) / float(mw), float(logical_h) / float(mh))
	# How much closer the frame is than the whole scene. A shot may close in as it goes:
	# the frame starts wide and ends a little nearer.
	var zoom_from := float(spec.get("fit_zoom", 1.0))
	var zoom_to := float(spec.get("fit_zoom_to", zoom_from))
	if zoom_from < 1.0:
		zoom_from = 1.0
	if zoom_to < 1.0:
		zoom_to = 1.0
	var zoom_now := lerpf(zoom_from, zoom_to, u)
	var scale := fit_scale * zoom_now
	# The window on the scene the frame shows, in the scene's own pixels.
	var win_w := maxi(1, int(round(float(logical_w) / scale)))
	var win_h := maxi(1, int(round(float(logical_h) / scale)))
	win_w = mini(win_w, mw)
	win_h = mini(win_h, mh)
	# The point of the scene the frame is centred on: the middle of the map, unless the
	# shot asks for another, and the shot may move that point. The move is given in the
	# scene's own pixels, and a shot that does not move it keeps the same place in view.
	var centre := [float(mw) * 0.5, float(mh) * 0.5]
	if spec.has("fit_pan") and spec.fit_pan is Array and spec.fit_pan.size() >= 2:
		centre = [float(spec.fit_pan[0]), float(spec.fit_pan[1])]
	var px := float(centre[0])
	var py := float(centre[1])
	if spec.has("pan_to") and spec.pan_to is Array and spec.pan_to.size() >= 2:
		var pf: Array = spec.get("pan_from", [px, py])
		var pt: Array = spec.pan_to
		# A pan that was not given in the scene's own pixels is treated as no move at all,
		# so that the whole map stays in frame.
		if pf.size() >= 2 and pt.size() >= 2:
			px = lerpf(float(pf[0]), float(pt[0]), u)
			py = lerpf(float(pf[1]), float(pt[1]), u)
	var src_x := int(round(px - float(win_w) * 0.5))
	var src_y := int(round(py - float(win_h) * 0.5))
	src_x = clampi(src_x, 0, maxi(0, mw - win_w))
	src_y = clampi(src_y, 0, maxi(0, mh - win_h))
	return {
		"x": 0, "y": 0, "w": mw, "h": mh, "zoom": 1,
		"fit": true, "fit_scale": scale, "fit_w": win_w, "fit_h": win_h,
		"fit_x": src_x, "fit_y": src_y,
	}

func _present(cam: Dictionary, shake: Vector2i = Vector2i.ZERO) -> void:
	if render_mode == "realism" and _native_plate is Image and _native_plate.get_width() > 100:
		var native: Image = _native_plate
		if native.get_width() != view_w or native.get_height() != view_h:
			native = _scale_lanczos(native, view_w, view_h)
		if world_tex == null:
			world_tex = ImageTexture.create_from_image(native)
		else:
			world_tex.set_image(native)
		draw_texture(world_tex, Vector2.ZERO)
		return
	var sx := clampi(int(cam.x) + shake.x, 0, maxi(0, master.get_width() - int(cam.w)))
	var sy := clampi(int(cam.y) + shake.y, 0, maxi(0, master.get_height() - int(cam.h)))
	var region: Image
	if bool(cam.get("fit", false)):
		# The whole scene, scaled down into the frame: nothing of it is cropped away.
		region = _fitted_region(cam)
	elif draw_scale == 1:
		region = master.get_region(Rect2i(sx, sy, int(cam.w), int(cam.h)))
		# A shake that would carry the view past the edge of the scene still moves the picture:
		# the scene's last row or column is drawn out over what the move uncovers.
		var lost := Vector2i(sx - (int(cam.x) + shake.x), sy - (int(cam.y) + shake.y))
		if lost != Vector2i.ZERO:
			region = _shifted_region(region, lost)
		if int(cam.zoom) > 1:
			region.resize(view_w, view_h, Image.INTERPOLATE_NEAREST)
	else:
		_log_anchors(cam)
		var canvas := _compose_canvas(cam)
		var crop_w := int(cam.w) * draw_scale
		var crop_h := int(cam.h) * draw_scale
		var crop_x := clampi(sx * draw_scale, 0, maxi(0, canvas.get_width() - crop_w))
		var crop_y := clampi(sy * draw_scale, 0, maxi(0, canvas.get_height() - crop_h))
		region = canvas.get_region(Rect2i(crop_x, crop_y, crop_w, crop_h))
		if region.get_width() != view_w or region.get_height() != view_h:
			region.resize(view_w, view_h, _sample_interp())
		if fixed_palette:
			region = _posterize(region)
	if world_tex == null:
		world_tex = ImageTexture.create_from_image(region)
	else:
		world_tex.set_image(region)
	draw_texture(world_tex, Vector2.ZERO)

# The fitted picture: the frame shows the whole scene, scaled to fill the frame. The
# pixel grid is kept: the picture is drawn with the same nearest-neighbour scaling the
# rest of the film uses.
func _fitted_region(cam: Dictionary) -> Image:
	var out := Image.create_empty(view_w, view_h, false, Image.FORMAT_RGBA8)
	out.fill(Color8(10, 11, 16, 255))
	# The window on the scene this frame shows, in the scene's own pixels.
	var fw := int(cam.get("fit_w", master.get_width()))
	var fh := int(cam.get("fit_h", master.get_height()))
	if fw <= 0 or fh <= 0:
		return out
	var src_x := clampi(int(cam.get("fit_x", 0)), 0, maxi(0, master.get_width() - fw))
	var src_y := clampi(int(cam.get("fit_y", 0)), 0, maxi(0, master.get_height() - fh))
	fw = mini(fw, master.get_width() - src_x)
	fh = mini(fh, master.get_height() - src_y)
	var piece: Image = master
	if draw_scale>1 and _shot_for(frame).has("settlement_start"):
		for op in sprite_ops:
			master.blend_rect(op.image, Rect2i(0,0,op.w,op.h),Vector2i(op.x,op.y))
	if src_x > 0 or src_y > 0 or fw < master.get_width() or fh < master.get_height():
		piece = master.get_region(Rect2i(src_x, src_y, maxi(1, fw), maxi(1, fh)))
	piece = piece.duplicate()
	piece.resize(view_w, view_h, Image.INTERPOLATE_NEAREST)
	out.blend_rect(piece, Rect2i(0, 0, view_w, view_h), Vector2i.ZERO)
	return out

func _paint_effects(scene: Dictionary, shot: Dictionary, index: int, cam: Dictionary) -> void:
	var weather := Rect2i(int(cam.x), int(cam.y), int(cam.w), int(cam.h))
	var scene_data: Dictionary = scene.data
	if shot.get("atmosphere") == "rain_neon" and draw_scale == 1:
		for k in range(84):
			var x := posmod(k*97 + k*k*11 - index, master.get_width())
			var y := posmod(k*71 + index*(5+k%4), master.get_height())
			for j in range(2+k%5):
				var px := x - floori(j*0.23)
				if px >= 0 and y+j < master.get_height():
					_plot(px, y+j, master.get_pixel(px, y+j).lerp(Color8(177,210,246), 0.32))
	for item in scene_data.get("ambient", []):
		if str(item.get("type", "")) != "effect":
			continue
		var kind := str(item.get("kind", ""))
		_draw_effect(kind, _clamp_rect(_rect_from(item.get("rect", null), _fallback_rect(kind, weather))), index, item.get("period", null), scene_data)
	for ev in shot.get("events", []):
		if str(ev.get("op", "")) != "effect":
			continue
		var start := int(ev.frame)
		var length := maxi(1, int(ev.get("frames", 1)))
		if index < start or index >= start + length:
			continue
		var kind := str(ev.get("kind", ""))
		var rect := _rect_from(ev.get("rect", null), _fallback_rect(kind, weather))
		if kind in ["muzzle_flash", "shell_eject", "hit_sparks", "parry_sparks", "wall_ricochet", "armor_chips", "explosion", "slash_arc", "speed_lines", "blood_burst", "blood_pool", "dust_puff", "impact_burst", "screen_flash", "tracer"]:
			if kind == "explosion" and not explosion_loaded:
				explosion_loaded = true
				var exp_path := library.path_join("props/explosion_pack/sheet.png").replace("\\", "/")
				if FileAccess.file_exists(exp_path):
					explosion_sheet = _load_image(exp_path, false)
			JuiceFX.paint_effect(master, kind, _clamp_rect(rect), index - start, length, ev, cam, explosion_sheet)
		elif kind != "screen_shake" and kind != "hit_stop" and kind != "hit_flash" and kind != "impact_frame" and kind != "impact_zoom" and kind != "scope":
			_draw_effect(kind, _clamp_rect(rect), index, ev.get("period", null), scene_data)
	# A telescopic sight is over everything else that is in the picture.
	for ev in shot.get("events", []):
		if str(ev.get("op", "")) != "effect" or str(ev.get("kind", "")) != "scope":
			continue
		var scope_start := int(ev.frame)
		var scope_length := maxi(1, int(ev.get("frames", 1)))
		if index >= scope_start and index < scope_start + scope_length:
			JuiceFX.paint_scope(master, cam, index - scope_start, scope_length, ev)

func _night_grade(rect: Rect2i) -> void:
	# A plate painted in daylight, shown at night: pull every pixel towards a cold dark blue.
	# List it before rain in the shot's events so the streaks stay bright on top.
	for y in range(rect.position.y, rect.position.y + rect.size.y):
		for x in range(rect.position.x, rect.position.x + rect.size.x):
			var p := master.get_pixel(x, y)
			master.set_pixel(x, y, Color(p.r * 0.34 + 0.01, p.g * 0.43 + 0.02, p.b * 0.62 + 0.05, p.a))


func _fallback_rect(kind: String, weather: Rect2i) -> Rect2i:
	match kind:
		"snow", "rain", "petals", "dust_haze", "embers", "night_grade":
			return weather
		"steam":
			return Rect2i(weather.position.x + int(weather.size.x / 2.0) - 12, weather.position.y + weather.size.y - 28, 24, 20)
		_:
			return Rect2i(weather.position.x + 8, weather.position.y + 8, mini(64, weather.size.x - 16), 14)

func _rect_from(value, fallback: Rect2i) -> Rect2i:
	if value is Array and value.size() >= 4:
		return Rect2i(int(value[0]), int(value[1]), int(value[2]), int(value[3]))
	return fallback

func _clamp_rect(rect: Rect2i) -> Rect2i:
	var mw := master.get_width()
	var mh := master.get_height()
	var x0 := clampi(rect.position.x, 0, mw)
	var y0 := clampi(rect.position.y, 0, mh)
	var x1 := clampi(rect.position.x + rect.size.x, 0, mw)
	var y1 := clampi(rect.position.y + rect.size.y, 0, mh)
	return Rect2i(x0, y0, maxi(0, x1 - x0), maxi(0, y1 - y0))

func _draw_effect(kind: String, rect: Rect2i, index: int, period, scene_data: Dictionary = {}) -> void:
	if rect.size.x <= 0 or rect.size.y <= 0:
		return
	match kind:
		"snow":
			_snow(rect, index)
		"rain":
			_rain(rect, index, scene_data)
		"dust_haze":
			_dust_haze(rect, index)
		"night_grade":
			_night_grade(rect)
		"embers":
			_embers(rect, index)
		"petals":
			_petals(rect, index)
		"steam":
			_steam(rect, index)
		"flicker":
			_flicker(rect, index, period)
		"neon_blink":
			_neon(rect, index)
		"window_glow":
			_window_glow(rect, index)

func _mix(n: int) -> int:
	var x := n & 2147483647
	x = (x ^ (x * 16777619)) & 2147483647
	x = (x ^ (x >> 13)) & 2147483647
	x = (x ^ (x * 2166136261)) & 2147483647
	return x

func _plot(x: int, y: int, color: Color) -> void:
	if x < 0 or y < 0 or x >= master.get_width() or y >= master.get_height():
		return
	master.set_pixel(x, y, color)

func _snow(rect: Rect2i, index: int) -> void:
	var count := clampi(int(float(rect.size.x * rect.size.y) * 0.025), 6, 1500)
	for i in count:
		var salt := _mix(i * 9176 + 13)
		var rate := 12 + salt % 13
		var fall := int(float(index) * float(rate) / 24.0)
		var drift_cycle := 48 + int(_mix(i + 5) % 49)
		var drift := posmod(int(float(index) / float(maxi(1, drift_cycle / 8))), 3) - 1
		var x := rect.position.x + posmod(int(salt / 3) + drift, rect.size.x)
		var y := rect.position.y + posmod(salt + fall, rect.size.y)
		_plot(x, y, Color8(228, 236, 248, 255))
		if salt % 5 == 0:
			_plot(x, y + 1, Color8(186, 204, 220, 255))

func _shelter_rects(scene_data: Dictionary) -> Array:
	var out: Array = []
	for raw in scene_data.get("shelter_rects", []):
		if raw is Array and raw.size() >= 4:
			out.append(Rect2i(int(raw[0]), int(raw[1]), int(raw[2]), int(raw[3])))
		elif raw is Dictionary:
			out.append(Rect2i(int(raw.get("x", 0)), int(raw.get("y", 0)), int(raw.get("w", raw.get("width", 0))), int(raw.get("h", raw.get("height", 0)))))
	return out


func _in_shelter(x: int, y: int, shelters: Array) -> bool:
	for box in shelters:
		var shelter: Rect2i = box
		if x >= shelter.position.x and y >= shelter.position.y and x < shelter.position.x + shelter.size.x and y < shelter.position.y + shelter.size.y:
			return true
	return false


func _shelter_covers_x(x: int, shelters: Array) -> bool:
	for box in shelters:
		var shelter: Rect2i = box
		if x >= shelter.position.x and x < shelter.position.x + shelter.size.x:
			return true
	return false


func _rain(rect: Rect2i, index: int, scene_data: Dictionary = {}) -> void:
	# Four depth layers. The layout seed is the global frame so a given frame is stable.
	var seed := _mix(frame * 9176 + 13)
	var tick := index
	var shelters := _shelter_rects(scene_data)
	var far_n := clampi(int(float(rect.size.x * rect.size.y) * 0.0035), 8, 240)
	for i in far_n:
		var salt := _mix(seed + i * 131 + 3)
		var step := 5 + salt % 4
		var shift := int(float(tick) / float(step))
		var x := rect.position.x + posmod(int(salt / 5) + int(shift / 2), rect.size.x)
		var y := rect.position.y + posmod(salt + shift, rect.size.y)
		_plot(x, y, Color8(168, 188, 204, 255))
	var mid_n := clampi(int(float(rect.size.x) / 16.0), 5, 28)
	for i in mid_n:
		var salt := _mix(seed + i * 4099 + 17)
		var step := 2 + salt % 2
		var shift := int(float(tick) / float(step))
		var x := rect.position.x + posmod(salt + shift, rect.size.x)
		var y := rect.position.y + posmod(int(salt / 7) + shift * 2, rect.size.y)
		if _in_shelter(x, y, shelters):
			continue
		var length := 4 + int(salt % 2)
		for k in length:
			var px := x - k
			var py := y - k * 2
			if _in_shelter(px, py, shelters):
				continue
			_plot(px, py, Color8(176, 204, 220, 255) if k < 2 else Color8(124, 156, 176, 255))
	var near_n := clampi(int(float(rect.size.x) / 48.0), 2, 8)
	for i in near_n:
		var salt := _mix(seed + i * 2741 + 29)
		var shift := int(float(tick) * 1.7)
		var x := rect.position.x + posmod(salt + shift, rect.size.x)
		var y := rect.position.y + posmod(int(salt / 3) + shift, rect.size.y)
		if _in_shelter(x, y, shelters):
			continue
		_plot(x, y, Color8(236, 246, 252, 255))
		_plot(x, y + 1, Color8(210, 228, 240, 255))
		_plot(x - 1, y - 1, Color8(186, 214, 228, 255))
	var ground_y := rect.position.y + rect.size.y - 5
	var puddles := clampi(int(float(rect.size.x) / 32.0), 3, 14)
	for i in puddles:
		var salt := _mix(seed + i * 101 + 7)
		var x := rect.position.x + posmod(salt, rect.size.x)
		if _shelter_covers_x(x, shelters):
			continue
		var phase := posmod(tick + int(salt % 11), 8)
		var ripple := 1 + phase % 3
		_plot(x, ground_y, Color8(198, 220, 230, 255))
		_plot(x - ripple, ground_y, Color8(146, 176, 196, 255))
		_plot(x + ripple, ground_y, Color8(146, 176, 196, 255))
		if phase % 2 == 0:
			_plot(x, ground_y - 1, Color8(220, 236, 244, 255))
	for box in shelters:
		var shelter: Rect2i = box
		if shelter.size.x <= 0:
			continue
		var drops := clampi(int(float(shelter.size.x) / 18.0), 2, 12)
		for i in drops:
			var salt := _mix(seed + i * 57 + shelter.position.x * 3 + shelter.position.y)
			var x := shelter.position.x + posmod(salt, maxi(1, shelter.size.x))
			var fall := posmod(tick + int(salt % 7), 6)
			var eave_y := shelter.position.y + 1 + fall
			_plot(x, eave_y, Color8(214, 230, 240, 255))
			_plot(x, eave_y + 1, Color8(156, 186, 206, 255))
			var lip_y := shelter.position.y + shelter.size.y + fall
			_plot(x, lip_y, Color8(226, 240, 248, 255))
			_plot(x, lip_y + 1, Color8(168, 196, 214, 255))


func _dust_haze(rect: Rect2i, index: int) -> void:
	var seed := _mix(frame * 4093 + 5)
	var bands := clampi(int(float(rect.size.y) / 28.0), 4, 10)
	for i in bands:
		var salt := _mix(seed + i * 173)
		var y := rect.position.y + posmod(salt, rect.size.y)
		var drift := int(float(index) * float(1 + i % 3))
		var step := 4 + i % 3
		for k in range(0, rect.size.x, step):
			if _mix(seed + i * 131 + k) % 3 != 0:
				continue
			var x := rect.position.x + posmod(k + drift + int(salt / 9), rect.size.x)
			_blend(x, y, Color8(176, 140, 96, 78))
			_blend(x + 1, y, Color8(150, 118, 82, 52))
			if i % 2 == 0:
				_blend(x, y + 1, Color8(132, 104, 74, 36))


func _embers(rect: Rect2i, index: int) -> void:
	var seed := _mix(frame * 2011 + 9)
	var count := clampi(int(float(rect.size.x) / 22.0), 4, 22)
	for i in count:
		var salt := _mix(seed + i * 97 + 11)
		var rise := int(float(index) * float(7 + salt % 5) / 8.0)
		var sway := roundi(sin(float(index) * 0.35 + float(i)) * 2.0)
		var x := rect.position.x + posmod(int(salt / 3) + sway, rect.size.x)
		var y := rect.position.y + rect.size.y - 1 - posmod(int(salt / 11) + rise, rect.size.y)
		var hot := (index + i) % 3 == 0
		_plot(x, y, Color8(255, 228, 150, 255) if hot else Color8(232, 120, 48, 255))
		_plot(x, y + 1, Color8(168, 64, 28, 255))
		if salt % 4 == 0:
			_plot(x + 1, y, Color8(255, 176, 64, 255))


func _active_point_lights(scene: Dictionary, shot: Dictionary) -> Array:
	var lights: Array = []
	var data: Dictionary = scene.get("data", {})
	for raw in data.get("point_lights", []):
		if not (raw is Dictionary):
			continue
		var col := _parse_color(str(raw.get("color", "#fae0a4")), Color8(250, 224, 164, 255))
		lights.append({
			"x": int(raw.get("x", 0)),
			"y": int(raw.get("y", 0)),
			"radius": maxf(8.0, float(raw.get("radius", 96.0))),
			"intensity": maxf(0.0, float(raw.get("intensity", 1.0))),
			"r": col.r8,
			"g": col.g8,
			"b": col.b8,
		})
	if shot.is_empty():
		return lights
	for ev in shot.get("events", []):
		if str(ev.get("op", "")) != "effect":
			continue
		var kind := str(ev.get("kind", ""))
		if kind != "muzzle_flash" and kind != "explosion" and kind != "parry_sparks":
			continue
		var start := int(ev.get("frame", 0))
		var length := maxi(1, int(ev.get("frames", 1)))
		if frame < start or frame >= start + length:
			continue
		var fallback := Rect2i(int(ev.get("x", 0)), int(ev.get("y", 0)), 8, 8)
		var rect := _rect_from(ev.get("rect", null), fallback)
		var radius := 64.0
		var intensity := 1.2
		var col := Color8(255, 220, 140, 255)
		if kind == "explosion":
			radius = 110.0
			intensity = 1.55
			col = Color8(255, 150, 64, 255)
		elif kind == "parry_sparks":
			radius = 48.0
			intensity = 1.05
			col = Color8(255, 236, 186, 255)
		lights.append({
			"x": rect.position.x + int(rect.size.x / 2.0),
			"y": rect.position.y + int(rect.size.y / 2.0),
			"radius": radius,
			"intensity": intensity,
			"r": col.r8,
			"g": col.g8,
			"b": col.b8,
		})
	return lights


func _nearest_light_bias(top: Vector2i, image_size: Vector2i, lights: Array) -> Dictionary:
	if lights.is_empty() or image_size.x <= 0 or image_size.y <= 0:
		return {}
	var cx := top.x + int(image_size.x / 2.0)
	var cy := top.y + int(image_size.y / 2.0)
	var best: Dictionary = {}
	var best_d := 1000000.0
	for raw in lights:
		var light: Dictionary = raw
		var hx := float(int(light.x) - cx)
		var hy := float(int(light.y) - cy)
		var dist := sqrt(hx * hx + hy * hy * 0.35)
		if dist < best_d:
			best_d = dist
			best = light
	if best.is_empty():
		return {}
	var radius := float(best.radius)
	if best_d >= radius:
		return {}
	var falloff := (1.0 - best_d / radius)
	falloff = falloff * falloff * float(best.intensity)
	var hx_abs := absi(int(best.x) - cx)
	var under := hx_abs <= 36
	# No floor for an actor under the lamp: a forced 0.62 turned the whole sprite
	# into a flat lamp-coloured silhouette the moment it crossed that column.
	falloff = clampf(falloff, 0.0, 1.0)
	var sign := 1 if int(best.x) >= cx else -1
	var shadow_dx := -sign * clampi(1 + roundi(5.0 * clampf(falloff, 0.0, 1.0)), 1, 6)
	return {
		"falloff": falloff,
		"sign": sign,
		"under": under,
		"above": int(best.y) < cy,
		"r": int(best.r),
		"g": int(best.g),
		"b": int(best.b),
		"shadow_dx": shadow_dx,
	}


func _shade_actor_point_light(image: Image, bias: Dictionary) -> Image:
	if bias.is_empty():
		return image
	var falloff := float(bias.get("falloff", 0.0))
	if falloff <= 0.01:
		return image
	var shaded: Image = image.duplicate()
	var width: int = shaded.get_width()
	var height: int = shaded.get_height()
	var half_w := maxf(1.0, float(width) * 0.5)
	var half_h := maxf(1.0, float(height) * 0.5)
	var sign := int(bias.get("sign", 1))
	var lr := int(bias.get("r", 250))
	var lg := int(bias.get("g", 210))
	var lb := int(bias.get("b", 140))
	var above := bool(bias.get("above", true))
	var under := bool(bias.get("under", false))
	for y in height:
		var vertical := 0.0
		if above:
			vertical = clampf((half_h - float(y)) / half_h, 0.0, 1.0)
		for x in width:
			var color: Color = shaded.get_pixel(x, y)
			if color.a8 == 0:
				continue
			var side := float(x - int(half_w)) * float(sign) / half_w
			var lit := 0.0
			if under:
				lit = clampf(0.72 + 0.28 * side + 0.16 * vertical, 0.4, 1.2)
			elif side >= 0.0:
				lit = clampf(0.28 + 0.72 * side + 0.14 * vertical, 0.0, 1.15)
			if lit > 0.0:
				var lift := clampf(falloff * lit, 0.0, 1.0)
				var nr := clampi(color.r8 + roundi(float(lr - color.r8) * 0.30 * lift + 10.0 * lift), 0, 255)
				var ng := clampi(color.g8 + roundi(float(lg - color.g8) * 0.22 * lift + 5.0 * lift), 0, 255)
				var nb := clampi(color.b8 + roundi(float(lb - color.b8) * 0.06 * lift - 5.0 * lift), 0, 255)
				shaded.set_pixel(x, y, Color8(nr, ng, nb, color.a8))
			else:
				var dark := clampf(falloff * (-side) * 0.75, 0.0, 1.0)
				var nr2 := clampi(color.r8 - roundi(18.0 * dark), 0, 255)
				var ng2 := clampi(color.g8 - roundi(12.0 * dark), 0, 255)
				var nb2 := clampi(color.b8 - roundi(4.0 * dark), 0, 255)
				shaded.set_pixel(x, y, Color8(nr2, ng2, nb2, color.a8))
	return shaded


func _paint_wet_reflection(image: Image, top: Vector2i, foot_y: int) -> void:
	var src_w := image.get_width()
	var src_h := image.get_height()
	if src_w <= 1 or src_h <= 1:
		return
	var ref_h := clampi(int(float(src_h) * 0.22), 8, 22)
	for dy in ref_h:
		var src_y := src_h - 1 - int(float(dy) * float(src_h) / float(ref_h))
		src_y = clampi(src_y, 0, src_h - 1)
		var wave := roundi(sin(float(dy) * 1.15 + float(frame) * 0.65) * 1.4)
		var fade := 1.0 - float(dy) / float(ref_h)
		var alpha := clampi(roundi(128.0 * fade), 28, 170)
		for dx in src_w:
			var color: Color = image.get_pixel(dx, src_y)
			if color.a8 == 0:
				continue
			var x := top.x + dx + wave
			var y := foot_y + 1 + dy
			_blend(x, y, Color8(
				clampi(int(float(color.r8) * 0.42), 0, 255),
				clampi(int(float(color.g8) * 0.52), 0, 255),
				clampi(int(minf(255.0, float(color.b8) * 0.75 + 32.0)), 0, 255),
				alpha))


func _prepare_closeup(id: String) -> Dictionary:
	if closeups.has(id):
		return closeups[id]
	var folder := library.path_join("closeups").path_join(id).replace("\\", "/")
	var json_path := folder.path_join("closeup.json")
	var sheet_path := folder.path_join("sheet.png")
	var hi_path := folder.path_join("sheet_hi.png")
	var empty := {"ok": false}
	if id == "" or not FileAccess.file_exists(json_path) or not FileAccess.file_exists(sheet_path):
		closeups[id] = empty
		return empty
	var data := _read_json(json_path)
	var use_hi := render_mode == "realism" and FileAccess.file_exists(hi_path)
	var sheet: Image = Image.load_from_file(hi_path if use_hi else sheet_path)
	if data.is_empty() or sheet == null or sheet.is_empty():
		closeups[id] = empty
		return empty
	if sheet.get_format() != Image.FORMAT_RGBA8:
		sheet.convert(Image.FORMAT_RGBA8)
	var cell = data.get("cell", [320, 180])
	var cw := 320
	var ch := 180
	if cell is Array and cell.size() >= 2:
		cw = maxi(1, int(cell[0]))
		ch = maxi(1, int(cell[1]))
	var frames := int(data.get("frames", 0))
	if frames <= 0:
		frames = maxi(1, int(sheet.get_width() / float(cw)))
	var native_plate := false
	if use_hi and sheet.get_width() > cw and sheet.get_height() > ch:
		# sheet_hi is the delivery plate, not another 320×180 strip to multiply by draw_scale.
		native_plate = true
		frames = 1
		cw = sheet.get_width()
		ch = sheet.get_height()
		print("hi-closeup ", id, " ", cw, "x", ch)
	var textures: Array = []
	for idx in frames:
		var origin_x := mini(idx * cw, maxi(0, sheet.get_width() - cw))
		var tile: Image = sheet.get_region(Rect2i(origin_x, 0, cw, ch))
		if aspect == "portrait":
			var crop_w := mini(logical_w, tile.get_width())
			var crop_x := maxi(0, int((float(tile.get_width() - crop_w)) / 2.0))
			tile = tile.get_region(Rect2i(crop_x, 0, crop_w, tile.get_height()))
		if draw_scale > 1 and not native_plate:
			tile = _scale_image(tile, tile.get_width() * draw_scale, tile.get_height() * draw_scale)
		textures.append(ImageTexture.create_from_image(tile))
	var packed := {
		"ok": true,
		"sheet": sheet,
		"textures": textures,
		"cell_w": cw,
		"cell_h": ch,
		"frames": frames,
		"fps": maxi(1, int(data.get("fps", 4))),
		"native": native_plate,
	}
	closeups[id] = packed
	return packed


func _paint_closeup_plate(shot: Dictionary) -> void:
	if not shot.has("closeup_plate") or shot.get("closeup_plate") == null:
		return
	var spec = shot.get("closeup_plate")
	var id := ""
	var fps := -1
	if spec is String:
		id = str(spec)
	elif spec is Dictionary:
		id = str(spec.get("id", ""))
		if spec.has("fps"):
			fps = int(spec.get("fps"))
	else:
		return
	if id == "":
		return
	var plate := _prepare_closeup(id)
	if not bool(plate.get("ok", false)):
		return
	if fps <= 0:
		fps = int(plate.get("fps", 4))
	fps = maxi(1, fps)
	var textures: Array = plate.get("textures", [])
	if textures.is_empty():
		return
	var local := maxi(0, frame - int(shot.get("start_frame", 0)))
	var index := posmod(int(float(local) * float(fps) / 24.0), textures.size())
	var tex: ImageTexture = textures[index]
	if render_mode == "realism" and bool(plate.get("native", false)):
		var length := maxi(1, int(shot.get("end_frame", 0)) - int(shot.get("start_frame", 0)))
		var push := clampf(float(local) / float(maxi(1, length - 1)), 0.0, 1.0)
		var zoom := lerpf(1.0, 1.03, push)
		var dw := float(tex.get_width()) * zoom
		var dh := float(tex.get_height()) * zoom
		draw_texture_rect(tex, Rect2((float(view_w) - dw) * 0.5, (float(view_h) - dh) * 0.5, dw, dh), false)
		_paint_closeup_rain(local)
		return
	var dx := int((float(view_w - tex.get_width())) / 2.0)
	var dy := int((float(view_h - tex.get_height())) / 2.0)
	if textures.size() <= 1:
		dy += int(round(sin(float(local) * 0.16) * 16.0))
	draw_texture(tex, Vector2(dx, dy))


func _petals(rect: Rect2i, index: int) -> void:
	var count := clampi(int(float(rect.size.x * rect.size.y) * 0.008), 3, 240)
	for i in count:
		var salt := _mix(i * 2741 + 19)
		var step := 4 + salt % 5
		var shift := int(float(index) / float(step))
		var sway := posmod(int(float(index) / 8.0) + i, 5) - 2
		var x := rect.position.x + posmod(salt + sway, rect.size.x)
		var y := rect.position.y + posmod(int(salt / 5) + shift, rect.size.y)
		_plot(x, y, Color8(232, 160, 176, 255))
		if salt % 4 == 0:
			_plot(x + 1, y, Color8(244, 204, 210, 255))

func _steam(rect: Rect2i, index: int) -> void:
	var height := mini(rect.size.y, 24)
	if rect.size.y >= 8:
		height = clampi(height, 8, mini(24, rect.size.y))
	var band := Rect2i(rect.position.x, rect.position.y + rect.size.y - height, rect.size.x, height)
	var puffs := clampi(int(band.size.x / 4.0), 3, 12)
	for i in puffs:
		var salt := _mix(i * 101 + rect.position.x)
		var step := 6 + salt % 7
		var rise := int(float(index) / float(step))
		var base_x := band.position.x + posmod(salt, maxi(1, band.size.x))
		var y := band.position.y + band.size.y - 1 - posmod(rise + int(salt / 3), band.size.y)
		var wobble := posmod(int(float(index) / 8.0) + i, 3) - 1
		_plot(base_x + wobble, y, Color8(214, 218, 224, 255))
		_plot(base_x + wobble + 1, y, Color8(186, 192, 202, 255))
		if posmod(rise, 4) != 0:
			_plot(base_x + wobble, y - 1, Color8(236, 240, 244, 255))

func _flicker(rect: Rect2i, index: int, period) -> void:
	if _flicker_on(index, period):
		_shift_radial(rect, 22, 16, 4)
	else:
		_shift_radial(rect, -12, -12, -14)


func _shift_radial(rect: Rect2i, add_r: int, add_g: int, add_b: int) -> void:
	var rx := maxf(1.0, float(rect.size.x) * 0.5)
	var ry := maxf(1.0, float(rect.size.y) * 0.5)
	var cx := float(rect.position.x) + rx
	var cy := float(rect.position.y) + ry
	var x0 := rect.position.x
	var y0 := rect.position.y
	for y in range(y0, y0 + rect.size.y):
		if y < 0 or y >= master.get_height():
			continue
		var ny := (float(y) + 0.5 - cy) / ry
		var ny2 := ny * ny
		if ny2 >= 1.0:
			continue
		for x in range(x0, x0 + rect.size.x):
			if x < 0 or x >= master.get_width():
				continue
			var nx := (float(x) + 0.5 - cx) / rx
			var d2 := nx * nx + ny2
			if d2 >= 1.0:
				continue
			var color := master.get_pixel(x, y)
			if color.a8 < 128:
				continue
			var falloff := pow(1.0 - d2, 2.0)
			var dr := roundi(float(add_r) * falloff)
			var dg := roundi(float(add_g) * falloff)
			var db := roundi(float(add_b) * falloff)
			master.set_pixel(x, y, Color8(clampi(color.r8 + dr, 0, 255), clampi(color.g8 + dg, 0, 255), clampi(color.b8 + db, 0, 255), 255))

func _flicker_on(index: int, period) -> bool:
	var pair := _period_pair(period, 40, 160)
	var lo: int = pair[0]
	var hi: int = pair[1]
	var cursor := 0
	var bright := true
	var guard := 0
	while cursor <= index and guard < 8192:
		var span := lo + (_mix(cursor + 91) % (hi - lo + 1))
		if not bright:
			span = maxi(3, int(float(lo) / 8.0))
		if index < cursor + span:
			return bright
		cursor += span
		bright = not bright
		guard += 1
	return true

func _period_pair(period, lo: int, hi: int) -> Array:
	if period is Array and period.size() >= 2:
		var left := maxi(1, int(period[0]))
		return [left, maxi(left, int(period[1]))]
	if period is float or period is int:
		var value := maxi(1, int(period))
		return [value, value]
	return [lo, hi]

func _neon(rect: Rect2i, index: int) -> void:
	var on_len := 24 + _mix(rect.position.x * 13 + rect.position.y + 3) % 25
	var off_len := 8 + _mix(rect.position.y * 9 + 11) % 9
	if posmod(index, on_len + off_len) < on_len:
		_shift_rect(rect, 10, 34, 40)
	else:
		_shift_rect(rect, -24, -22, -18)

func _window_glow(rect: Rect2i, index: int) -> void:
	var period := 72
	var phase := posmod(index, period)
	var third := maxi(1, int(period / 3.0))
	var level := 0
	if phase < third:
		level = 18
	elif phase >= third * 2:
		level = -14
	if level != 0:
		_shift_rect(rect, level, int(float(level) * 0.85), int(float(level) * 0.35))

func _shift_rect(rect: Rect2i, add_r: int, add_g: int, add_b: int) -> void:
	var x0 := rect.position.x
	var y0 := rect.position.y
	for y in range(y0, y0 + rect.size.y):
		for x in range(x0, x0 + rect.size.x):
			if x < 0 or y < 0 or x >= master.get_width() or y >= master.get_height():
				continue
			var color := master.get_pixel(x, y)
			if color.a8 < 128:
				continue
			master.set_pixel(x, y, Color8(clampi(color.r8 + add_r, 0, 255), clampi(color.g8 + add_g, 0, 255), clampi(color.b8 + add_b, 0, 255), 255))

func _paint_debug_hud(shot: Dictionary, actors: Dictionary, cam: Dictionary) -> void:
	if output_mode != "debug" or font == null:
		return
	var shot_id := str(shot.get("id", "-"))
	var header := "%s  %d/%d  cam(%d,%d,%d)" % [
		shot_id, frame, total_frames,
		int(cam.get("x", 0)), int(cam.get("y", 0)), int(cam.get("zoom", 1)),
	]
	var bits := PackedStringArray()
	for actor_id in actors:
		var sample: Dictionary = actors[actor_id]
		bits.append("%s(%d,%d,%s)" % [
			str(actor_id), int(sample.get("x", 0)), int(sample.get("y", 0)), str(sample.get("action", "")),
		])
		if bits.size() >= 3:
			break
	var actor_text := "actor(-)"
	if bits.size() > 0:
		actor_text = " ".join(bits)
	var width := mini(view_w, maxi(_text_width(header), _text_width(actor_text)) + 6)
	var height := 4 + LINE_STEP * 2
	draw_rect(Rect2(0, 0, width, height), Color8(12, 14, 22, 255))
	draw_string(font, Vector2(2, 2 + INK_ABOVE), header, HORIZONTAL_ALIGNMENT_LEFT, -1, FONT_SIZE, Color8(186, 230, 126, 255))
	draw_string(font, Vector2(2, 2 + INK_ABOVE + LINE_STEP), actor_text, HORIZONTAL_ALIGNMENT_LEFT, -1, FONT_SIZE, Color8(232, 236, 214, 255))

func _paint_cards(shot: Dictionary, index: int) -> void:
	if font == null:
		return
	var scaled_ui := draw_scale != 1
	if scaled_ui:
		draw_set_transform(Vector2.ZERO, 0.0, Vector2(float(draw_scale), float(draw_scale)))
		view_w = logical_w
		view_h = logical_h
	var shown := 0
	for ev in shot.get("events", []):
		if str(ev.get("op", "")) != "card":
			continue
		var start := int(ev.frame)
		var length := maxi(1, int(ev.get("frames", 1)))
		if index < start or index >= start + length:
			continue
		_draw_card(str(ev.get("kind", "notice")), str(ev.get("title", "")), str(ev.get("text", "")), shown)
		shown += 1
	if scaled_ui:
		view_w = logical_w * draw_scale
		view_h = logical_h * draw_scale
		draw_set_transform(Vector2.ZERO, 0.0, Vector2.ONE)

func _draw_card(kind: String, title: String, body: String, stack: int) -> void:
	match kind:
		"phone":
			_card_phone(title, body, stack)
		"sms":
			_card_sms(title, body, stack)
		"title":
			_card_title(title, body, stack)
		_:
			_card_notice(title, body, stack)

func _wrap(text: String, max_w: int) -> PackedStringArray:
	var lines := PackedStringArray()
	if font == null or text == "":
		return lines
	for chunk in text.replace("\r", "").split("\n"):
		var current := ""
		var i := 0
		while i < chunk.length():
			var ch := chunk.substr(i, 1)
			var trial := current + ch
			if current != "" and _text_width(trial) > max_w:
				lines.append(current)
				current = ""
				continue
			current = trial
			i += 1
		lines.append(current)
	return lines

func _limit(lines: PackedStringArray, cap: int) -> PackedStringArray:
	if lines.size() <= cap:
		return lines
	var out := PackedStringArray()
	for i in cap:
		out.append(lines[i])
	return out

func _text_width(text: String) -> int:
	return int(ceil(font.get_string_size(text, HORIZONTAL_ALIGNMENT_LEFT, -1, FONT_SIZE).x))

func _draw_lines(lines: PackedStringArray, x: int, top: int, color: Color, width: int, center: bool) -> void:
	var baseline := top + INK_ABOVE
	for line in lines:
		var dx := x
		if center:
			dx = x + maxi(0, int((float(width) - float(_text_width(line))) / 2.0))
		draw_string(font, Vector2(dx, baseline), line, HORIZONTAL_ALIGNMENT_LEFT, -1, FONT_SIZE, color)
		baseline += LINE_STEP

func _card_phone(title: String, body: String, stack: int) -> void:
	var w := mini(176, view_w - 16)
	var text_w := w - 16
	var title_lines := _limit(_wrap(title, text_w), 1)
	var body_lines := _limit(_wrap(body, text_w), 3 if aspect == "portrait" else 2)
	var title_n := maxi(1, title_lines.size())
	var body_n := maxi(1, body_lines.size())
	var h := 5 + title_n * LINE_STEP + 4 + body_n * LINE_STEP + 7
	var x := int(float(view_w - w) / 2.0)
	var y := clampi(view_h - h - (12 if aspect == "landscape" else 10) - stack * 6, 4, maxi(4, view_h - h - 2))
	draw_rect(Rect2(x, y, w, h), Color8(16, 20, 32, 255))
	draw_rect(Rect2(x + 3, y + 4, w - 6, h - 9), Color8(232, 246, 238, 255))
	draw_rect(Rect2(x + int(w / 2.0) - 8, y + 1, 16, 2), Color8(48, 56, 72, 255))
	draw_rect(Rect2(x + 3, y + 4, w - 6, title_n * LINE_STEP), Color8(24, 104, 92, 255))
	_draw_lines(title_lines, x + 8, y + 5, Color8(244, 255, 248, 255), text_w, false)
	_draw_lines(body_lines, x + 8, y + 7 + title_n * LINE_STEP, Color8(22, 32, 28, 255), text_w, false)
	draw_rect(Rect2(x + int(w / 2.0) - 5, y + h - 4, 10, 2), Color8(158, 176, 192, 255))

func _card_sms(title: String, body: String, stack: int) -> void:
	var w := mini(168, view_w - 20)
	var text_w := w - 12
	var title_lines := _limit(_wrap(title, text_w), 1)
	var body_lines := _limit(_wrap(body, text_w), 4)
	var h := 8 + maxi(1, title_lines.size()) * LINE_STEP + maxi(1, body_lines.size()) * LINE_STEP
	var x := 8
	var y := clampi(view_h - h - 16 - stack * 6, 4, maxi(4, view_h - h - 2))
	draw_rect(Rect2(x, y, w, h), Color8(143, 208, 196, 255))
	draw_rect(Rect2(x + 1, y + 1, w - 2, h - 2), Color8(22, 32, 44, 255))
	draw_rect(Rect2(x + 6, y + h, 3, 1), Color8(143, 208, 196, 255))
	draw_rect(Rect2(x + 8, y + h + 1, 2, 1), Color8(143, 208, 196, 255))
	_draw_lines(title_lines, x + 6, y + 3, Color8(255, 210, 122, 255), text_w, false)
	_draw_lines(body_lines, x + 6, y + 3 + maxi(1, title_lines.size()) * LINE_STEP, Color8(236, 248, 255, 255), text_w, false)

func _card_notice(title: String, body: String, stack: int) -> void:
	var w := mini(188, view_w - 12)
	var text_w := w - 16
	var title_lines := _limit(_wrap(title, text_w), 2)
	var body_lines := _limit(_wrap(body, text_w), 4)
	var h := 12 + maxi(1, title_lines.size()) * LINE_STEP + maxi(body_lines.size(), 1) * LINE_STEP
	var x := int(float(view_w - w) / 2.0)
	var y := clampi(int(float(view_h - h) / 2.0) - stack * 4, 4, maxi(4, view_h - h - 2))
	draw_rect(Rect2(x, y, w, h), Color8(61, 42, 28, 255))
	draw_rect(Rect2(x + 2, y + 2, w - 4, h - 4), Color8(246, 226, 180, 255))
	draw_rect(Rect2(x + 4, y + 4, w - 8, 1), Color8(196, 163, 106, 255))
	draw_rect(Rect2(x + int(w / 2.0) - 2, y + 1, 4, 4), Color8(196, 69, 60, 255))
	_draw_lines(title_lines, x + 8, y + 7, Color8(61, 42, 28, 255), text_w, true)
	_draw_lines(body_lines, x + 8, y + 8 + maxi(1, title_lines.size()) * LINE_STEP, Color8(42, 33, 24, 255), text_w, false)

func _card_title(title: String, body: String, stack: int) -> void:
	var w := view_w - 16
	var text_w := w - 12
	var title_lines := _limit(_wrap(title, text_w), 2)
	var body_lines := _limit(_wrap(body, text_w), 3)
	var h := 8 + maxi(1, title_lines.size()) * LINE_STEP + maxi(body_lines.size(), 0) * LINE_STEP
	var x := 8
	# The card sits across the top of the frame: the words of the film are burned into the
	# bottom of the picture, and a card down there would sit on top of them. The card is
	# short (one second) and thin, so it covers the sky and not the street.
	var top_y := 6 if aspect != "portrait" else int(float(view_h - h) / 2.0)
	var y := clampi(top_y + stack * 4, 4, maxi(4, view_h - h - 2))
	draw_rect(Rect2(x, y, w, h), Color8(16, 20, 28, 235))
	draw_rect(Rect2(x, y, w, 1), Color8(255, 210, 122, 255))
	draw_rect(Rect2(x, y + h - 1, w, 1), Color8(255, 210, 122, 255))
	_draw_lines(title_lines, x + 6, y + 3, Color8(255, 210, 122, 255), text_w, true)
	_draw_lines(body_lines, x + 6, y + 4 + maxi(1, title_lines.size()) * LINE_STEP, Color8(244, 234, 212, 255), text_w, true)

func _parse_color(hex: String, fallback: Color) -> Color:
	if hex.begins_with("#") and (hex.length() == 7 or hex.length() == 9):
		return Color.html(hex)
	return fallback


func _unit_sprite(image: Image, divisor: int) -> Image:
	if divisor == 2:
		return _nearest_half(image)
	var unit := image.duplicate() as Image
	unit.resize(maxi(1, roundi(float(image.get_width()) / divisor)), maxi(1, roundi(float(image.get_height()) / divisor)), Image.INTERPOLATE_BILINEAR)
	return unit
