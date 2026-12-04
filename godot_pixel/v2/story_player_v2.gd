extends Node2D

const MASTER := 320
const FONT_SIZE := 12
const INK_ABOVE := 10
const LINE_STEP := 14
const DEFAULT_HAND := Vector2i(36, 38)
const RoadArt = preload("res://road_art.gd")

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
var tint_cache := {}
var prop_centers := {}

func _ready() -> void:
	var args := OS.get_cmdline_user_args()
	aspect = "portrait" if args.size() >= 1 and str(args[0]) == "portrait" else "landscape"
	if aspect == "portrait":
		view_w = 180
		view_h = 320
	else:
		view_w = 320
		view_h = 180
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
	if args.size() >= 3:
		frame = clampi(int(args[2]), 0, total_frames - 1) - 1
	library = stage_dir.path_join(str(stage.get("library", "pixel_library"))).replace("\\", "/")
	_load_font(library.path_join("fonts/default.ttf").replace("\\", "/"))
	master = Image.create_empty(MASTER, MASTER, false, Image.FORMAT_RGBA8)
	texture_filter = TEXTURE_FILTER_NEAREST
	texture_repeat = TEXTURE_REPEAT_DISABLED
	loaded = true
	print("pixel-v2 ", aspect, " ", view_w, "x", view_h, " frames ", total_frames)

func _process(_delta: float) -> void:
	if not loaded:
		return
	frame = mini(frame + 1, total_frames - 1)
	queue_redraw()

func _draw() -> void:
	if not loaded or frame < 0:
		return
	var shot := _shot_for(frame)
	var actors := _actor_samples(shot, frame)
	var prop_items := _prop_runtime(shot, frame)
	var states := _scene_runtime(shot, frame)
	var scene: Dictionary = _prepare_scene(str(shot.get("scene_id", "")))
	prop_centers.clear()
	_paint_world(scene, states, actors, prop_items)
	var cam := _camera(shot, actors)
	_paint_effects(scene, shot, frame, cam)
	_present(cam)
	_paint_cards(shot, frame)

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
	return {
		"x": roundi(lerpf(float(origin[0]), float(dest[0]), t)),
		"y": roundi(lerpf(float(origin[1]), float(dest[1]), t)),
		"action": str(track.get("action", "idle")),
		"facing": int(track.get("facing", 1)),
		"dir": str(track.get("dir", "front")),
		"start": start,
		"scale": _scale_of(track, actor),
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
		items.append({
			"id": str(raw.id),
			"holder": holder,
			"at": at,
			"mounted": bool(raw.get("mount", false)),
			"state": str(raw.get("state", "default")),
			"state_frame": int(shot.get("start_frame", 0)),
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
					item.at = ev.get("at", item.at)
			"vehicle_mount":
				if item != null:
					item.holder = str(ev.get("actor", ""))
					item.at = null
					item.mounted = true
			"vehicle_dismount":
				if item != null:
					item.mounted = false
					item.holder = ""
					item.at = ev.get("at", item.at)
			"prop_state":
				if item != null:
					item.state = str(ev.get("state", item.state))
					item.state_frame = int(ev.frame)
	return items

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
	var packed := {
		"data": data,
		"bg": bg,
		"fg": fg,
		"occluders": occluders,
		"layers": layers,
		"master_size": _scene_master_size(data, bg),
		"shadow": _parse_color(str(data.get("light", {}).get("shadow", "#00000066")), Color8(0, 0, 0, 102)),
		"tint": _parse_color(str(data.get("light", {}).get("actor_tint", "#ffffff")), Color8(255, 255, 255, 255)),
	}
	scenes[scene_id] = packed
	return packed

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
	var packed := {
		"id": char_id,
		"cell": cell,
		"foot": foot,
		"shadow_w": int(data.get("shadow_w", 20)),
		"actions": actions,
		"frames": frames,
	}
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
	var packed := {
		"id": prop_id,
		"cell": cell,
		"foot": foot,
		"seat": seat,
		"seat_space": str(data.get("seat_space", "")),
		"shadow_w": int(data.get("shadow_w", 0)),
		"states": states,
		"frames": frames,
	}
	props[prop_id] = packed
	return packed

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
	RoadArt.paint(master, spec, frame)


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
	var cx := w / 2 - gaze
	var turn := absi(yaw)
	var side_left := yaw < 0
	var side_width := clampi(roundi(float(turn - 16) * 1.55), 0, 72)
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
		_car_rect(0, y, 8 + inset, y + 1, body)
		_car_rect(8 + inset, y, 11 + inset, y + 1, trim)
		_car_rect(w - 8 - inset, y, w, y + 1, body)
		_car_rect(w - 11 - inset, y, w - 8 - inset, y + 1, trim)
		if y % 7 == 0:
			_plot(10 + inset, y, glint)
			_plot(w - 11 - inset, y, glint)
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
		_car_rect(side_x, 216, side_x + side_width, h, shadow)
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

func _paint_world(scene: Dictionary, states: Dictionary, actors: Dictionary, prop_items: Array) -> void:
	_ensure_master(scene)
	master.fill(Color8(12, 14, 22, 255))
	var bg: Image = scene.bg
	_blit_cover(bg)
	if scene.data.has("road_perspective"):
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
	var draw_list: Array = []
	var order := 0
	for actor_id in actors:
		var sample: Dictionary = actors[actor_id]
		draw_list.append({"kind": "actor", "id": actor_id, "x": int(sample.x), "y": int(sample.y), "ord": order})
		order += 1
	for item in prop_items:
		if str(item.holder) != "" or not (item.at is Array):
			continue
		draw_list.append({
			"kind": "prop", "item": item, "prop_id": _prop_id(str(item.id)),
			"x": int(item.at[0]), "y": int(item.at[1]), "ord": order,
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
	for occ in scene.occluders:
		draw_list.append({"kind": "occluder", "occ": occ, "x": int(occ.x), "y": int(occ.base_y), "ord": order})
		order += 1
	draw_list.sort_custom(_ysort)
	for entry in draw_list:
		var kind := str(entry.kind)
		if kind == "actor":
			_draw_actor(scene, actors[str(entry.id)], str(entry.id), prop_items)
		elif kind == "prop":
			if bool(entry.item.get("mounted", false)):
				continue
			_draw_ground_prop(scene, entry)
		elif kind == "occluder":
			var occ_image: Image = entry.occ.image
			master.blend_rect(occ_image, Rect2i(0, 0, occ_image.get_width(), occ_image.get_height()), Vector2i(int(entry.occ.x), int(entry.occ.y)))
	if scene.fg != null:
		_blend_cover(scene.fg)

func _ysort(a, b) -> bool:
	if int(a.y) != int(b.y):
		return int(a.y) < int(b.y)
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

func _draw_actor(scene: Dictionary, sample: Dictionary, actor_id: String, prop_items: Array) -> void:
	var char_id := _char_id(actor_id)
	if char_id == "":
		return
	var actor := _prepare_character(char_id)
	var action := _resolve_action(actor, str(sample.action))
	var dir_name := str(sample.get("dir", "front"))
	if dir_name != "front" and dir_name != "side" and dir_name != "back":
		dir_name = "front"
	var divisor := int(sample.get("scale", 1))
	if divisor != 2:
		divisor = 1
	var riding := false
	var planted := Vector2i(int(sample.x), int(sample.y))
	var saddle: bool = false
	for item in prop_items:
		if bool(item.get("mounted", false)) and str(item.holder) == actor_id:
			riding = true
			var mount := _draw_mount(scene, item, int(sample.x), int(sample.y), dir_name, int(sample.facing))
			planted = mount.point
			saddle = mount.saddle
			break
	if riding and actor.frames.has("ride"):
		action = "ride"
	var spec: Dictionary = actor.actions.get(action, {})
	var local := maxi(0, frame - int(sample.start))
	var index := _anim_index(local, spec)
	var facing := int(sample.facing)
	if facing == 0:
		facing = 1
	var directions: Dictionary = spec.get("directions", {})
	var flip_side := facing < 0 and (dir_name == "side" or directions.is_empty())
	var image := _actor_image(actor, action, index, dir_name, flip_side, scene.tint)
	var foot: Vector2i = actor.foot
	var cell: Vector2i = actor.cell
	var anchor_x := foot.x if not flip_side else cell.x - 1 - foot.x
	var anchor_y := foot.y
	if divisor == 2:
		image = _nearest_half(image)
		anchor_x = int(anchor_x / 2.0)
		anchor_y = int(anchor_y / 2.0)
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
	var shadow_w := int(actor.shadow_w)
	if divisor == 2:
		shadow_w = int(shadow_w / 2.0)
	if shadow_w > 0 and not riding:
		_shadow(int(sample.x), int(sample.y), shadow_w, scene.shadow)
	master.blend_rect(image, Rect2i(0, 0, image.get_width(), image.get_height()), top)
	var hand := _hand_point(spec, dir_name, index, cell.x, flip_side)
	if divisor == 2:
		hand = Vector2i(int(hand.x / 2.0), int(hand.y / 2.0))
	var hand_world := top + hand
	for item in prop_items:
		if str(item.holder) != actor_id or bool(item.get("mounted", false)):
			continue
		_draw_held_prop(item, hand_world, divisor)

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

func _draw_mount(scene: Dictionary, item: Dictionary, x: int, y: int, dir_name: String, facing: int) -> Dictionary:
	var prop_id := _prop_id(str(item.id))
	if prop_id == "":
		return {"point": Vector2i(x, y - 10), "saddle": false}
	var prop := _prepare_prop(prop_id)
	var state := dir_name if prop.frames.has(dir_name) else "default"
	var image := _prop_image(prop, state, int(item.get("state_frame", 0)))
	var foot: Vector2i = prop.foot
	var cell: Vector2i = prop.cell
	var flip := dir_name == "side" and facing < 0
	if flip:
		image = image.duplicate()
		image.flip_x()
	var anchor_x := cell.x - 1 - foot.x if flip else foot.x
	if int(prop.shadow_w) > 0:
		_shadow(x, y, int(prop.shadow_w), scene.shadow)
	master.blend_rect(image, Rect2i(0, 0, image.get_width(), image.get_height()), Vector2i(x - anchor_x, y - foot.y))
	if str(prop.seat_space) == "cell" and prop.seat is Vector2i:
		var seat: Vector2i = prop.seat
		var seat_x := seat.x if dir_name == "side" else foot.x
		if flip:
			seat_x = cell.x - 1 - seat_x
		return {"point": Vector2i(x - anchor_x + seat_x, y - seat.y), "saddle": true}
	return {"point": _rider_feet(prop, x, y, flip), "saddle": false}

func _actor_image(actor: Dictionary, action: String, index: int, dir_name: String, flip_side: bool, tint: Color) -> Image:
	var table: Dictionary = actor.frames[action]
	var cells: Array = table[dir_name] if table.has(dir_name) else table["front"]
	var idx := clampi(index, 0, cells.size() - 1)
	var base: Image = cells[idx].flip if flip_side else cells[idx].image
	if tint.r8 == 255 and tint.g8 == 255 and tint.b8 == 255:
		return base
	var key := "%s|%s|%s|%d|%d|%d%d%d" % [actor.id, action, dir_name, idx, int(flip_side), tint.r8, tint.g8, tint.b8]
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
	var hx := DEFAULT_HAND.x
	var hy := DEFAULT_HAND.y
	var directions: Dictionary = spec.get("directions", {})
	var view: Dictionary = directions.get(dir_name, {})
	var hands = view.get("hand", spec.get("hand"))
	if hands is Array and hands.size() > 0:
		var pair = hands[mini(index, hands.size() - 1)]
		if pair is Array and pair.size() >= 2:
			hx = int(pair[0])
			hy = int(pair[1])
	if flipped:
		hx = cell_w - 1 - hx
	return Vector2i(hx, hy)

func _draw_held_prop(item: Dictionary, hand_world: Vector2i, divisor: int) -> void:
	var prop_id := _prop_id(str(item.id))
	if prop_id == "":
		return
	var prop := _prepare_prop(prop_id)
	var image := _prop_image(prop, str(item.state), int(item.state_frame))
	var foot := prop.foot as Vector2i
	if divisor == 2:
		image = _nearest_half(image)
		foot = Vector2i(int(foot.x / 2.0), int(foot.y / 2.0))
	var top := hand_world - foot
	prop_centers[str(item.id)] = top + image.get_size() / 2
	master.blend_rect(image, Rect2i(0, 0, image.get_width(), image.get_height()), top)

func _draw_ground_prop(scene: Dictionary, entry: Dictionary) -> void:
	var prop_id := str(entry.prop_id)
	if prop_id == "":
		return
	var prop := _prepare_prop(prop_id)
	var item: Dictionary = entry.item
	var image := _prop_image(prop, str(item.get("state", "default")), int(item.get("state_frame", 0)))
	var foot: Vector2i = prop.foot
	var top := Vector2i(int(entry.x) - foot.x, int(entry.y) - foot.y)
	if item.has("id") and str(item.id) != "":
		prop_centers[str(item.id)] = top + image.get_size() / 2
	if int(prop.shadow_w) > 0:
		_shadow(int(entry.x), int(entry.y), int(prop.shadow_w), scene.shadow)
	master.blend_rect(image, Rect2i(0, 0, image.get_width(), image.get_height()), top)

func _prop_image(prop: Dictionary, state: String, state_frame: int) -> Image:
	var name := state if prop.frames.has(state) else ""
	if name == "" and prop.frames.has("default"):
		name = "default"
	if name == "":
		var names: Array = prop.frames.keys()
		name = str(names[0]) if not names.is_empty() else ""
	if name == "" or not prop.frames.has(name):
		return Image.create_empty(1, 1, false, Image.FORMAT_RGBA8)
	var spec: Dictionary = prop.states.get(name, {})
	var list: Array = prop.frames[name]
	var index := clampi(_anim_index(maxi(0, frame - state_frame), spec), 0, list.size() - 1)
	return list[index]

func _shadow(cx: int, cy: int, shadow_w: int, color: Color) -> void:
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
	var zoom := int(spec.get("zoom", 1))
	if zoom != 2 and zoom != 4:
		zoom = 1
	var win_w := int(float(view_w) / float(zoom))
	var win_h := int(float(view_h) / float(zoom))
	var x := int(spec.get("x", 0))
	var y := int(spec.get("y", 0))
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
	return {"x": x, "y": y, "w": win_w, "h": win_h, "zoom": zoom}

func _present(cam: Dictionary) -> void:
	var region := master.get_region(Rect2i(int(cam.x), int(cam.y), int(cam.w), int(cam.h)))
	if int(cam.zoom) > 1:
		region.resize(view_w, view_h, Image.INTERPOLATE_NEAREST)
	if world_tex == null:
		world_tex = ImageTexture.create_from_image(region)
	else:
		world_tex.set_image(region)
	draw_texture(world_tex, Vector2.ZERO)

func _paint_effects(scene: Dictionary, shot: Dictionary, index: int, cam: Dictionary) -> void:
	var weather := Rect2i(int(cam.x), int(cam.y), int(cam.w), int(cam.h))
	for item in scene.data.get("ambient", []):
		if str(item.get("type", "")) != "effect":
			continue
		var kind := str(item.get("kind", ""))
		_draw_effect(kind, _clamp_rect(_rect_from(item.get("rect", null), _fallback_rect(kind, weather))), index, item.get("period", null))
	for ev in shot.get("events", []):
		if str(ev.get("op", "")) != "effect":
			continue
		var start := int(ev.frame)
		var length := maxi(1, int(ev.get("frames", 1)))
		if index < start or index >= start + length:
			continue
		var kind := str(ev.get("kind", ""))
		var rect := _rect_from(ev.get("rect", null), _fallback_rect(kind, weather))
		_draw_effect(kind, _clamp_rect(rect), index, ev.get("period", null))

func _fallback_rect(kind: String, weather: Rect2i) -> Rect2i:
	match kind:
		"snow", "rain", "petals":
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

func _draw_effect(kind: String, rect: Rect2i, index: int, period) -> void:
	if rect.size.x <= 0 or rect.size.y <= 0:
		return
	match kind:
		"snow":
			_snow(rect, index)
		"rain":
			_rain(rect, index)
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

func _rain(rect: Rect2i, index: int) -> void:
	var count := clampi(int(float(rect.size.x * rect.size.y) * 0.012), 4, 800)
	for i in count:
		var salt := _mix(i * 4099 + 7)
		var step := 2 + salt % 3
		var shift := int(float(index) / float(step))
		var x := rect.position.x + posmod(salt + shift, rect.size.x)
		var y := rect.position.y + posmod(int(salt / 7) + shift, rect.size.y)
		_plot(x, y, Color8(176, 204, 220, 255))
		_plot(x - 1, y - 1, Color8(120, 154, 176, 255))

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
		_shift_rect(rect, 18, 16, 6)
	else:
		_shift_rect(rect, -14, -14, -16)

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

func _paint_cards(shot: Dictionary, index: int) -> void:
	if font == null:
		return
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
	var y := clampi(int(float(view_h - h) / 2.0) + stack * 4, 4, maxi(4, view_h - h - 2))
	draw_rect(Rect2(x, y, w, h), Color8(16, 20, 28, 255))
	draw_rect(Rect2(x, y, w, 1), Color8(255, 210, 122, 255))
	draw_rect(Rect2(x, y + h - 1, w, 1), Color8(255, 210, 122, 255))
	_draw_lines(title_lines, x + 6, y + 3, Color8(255, 210, 122, 255), text_w, true)
	_draw_lines(body_lines, x + 6, y + 4 + maxi(1, title_lines.size()) * LINE_STEP, Color8(244, 234, 212, 255), text_w, true)

func _parse_color(hex: String, fallback: Color) -> Color:
	if hex.begins_with("#") and (hex.length() == 7 or hex.length() == 9):
		return Color.html(hex)
	return fallback
