extends Node2D

const Art = preload("res://story_art.gd")
const PROP_X := {"radio": 145, "card_reader": 335, "door_A": 385, "recorder": 360}
const GROUND := 252
const CLOSED := -1000

var width := 320
var height := 180
var aspect := "landscape"
var frame := -1
var shot_index := 0
var event_index := 0
var stage: Dictionary
var shots: Array
var backgrounds := {}
var sprites := {}
var camera_origin := Vector2.ZERO
var camera_zoom := 1
var card_owner := "linlan"
var card_use_frame := CLOSED
var door_frame := CLOSED
var door_open := false
var radio_frame := CLOSED
var recorder_frame := CLOSED
var alarm_frame := CLOSED

func _ready() -> void:
	aspect = "portrait" if OS.get_cmdline_user_args().has("portrait") else "landscape"
	width = 180 if aspect == "portrait" else 320
	height = 320 if aspect == "portrait" else 180
	stage = JSON.parse_string(FileAccess.get_file_as_string("res://stage.json"))
	shots = stage.shots
	var initial: Dictionary = stage.get("initial_state", {})
	card_owner = initial.get("card_owner", "linlan")
	door_open = initial.get("door_open", false)
	for set_id in ["duty_station", "service_hall", "equipment_room"]:
		backgrounds[set_id] = Art.room(set_id)
	for actor_id in ["linlan", "chen"]:
		for action in ["idle", "walk", "turn", "reach", "use", "react"]:
			for subframe in range(6 if action == "walk" else 1):
				sprites[_sprite_key(actor_id, action, subframe)] = Art.character(actor_id, action, subframe)
	texture_filter = TEXTURE_FILTER_NEAREST

func _process(_delta: float) -> void:
	frame = mini(frame + 1, int(stage.total_frames) - 1)
	var shot: Dictionary = shots[shot_index]
	if frame >= shot.end_frame:
		shot_index += 1
		event_index = 0
		shot = shots[shot_index]
	var events: Array = shot.get("events", [])
	while event_index < events.size() and events[event_index].frame <= frame:
		_apply_event(events[event_index])
		event_index += 1
	queue_redraw()

func _apply_event(event: Dictionary) -> void:
	match event.op:
		"prop_transfer": card_owner = event.to
		"prop_use": card_use_frame = frame
		"set_state":
			door_open = event.state == "open"
			door_frame = frame
		"radio_call": radio_frame = frame
		"recorder_reveal": recorder_frame = frame
		"alarm": alarm_frame = frame

func _draw() -> void:
	if frame < 0 or not is_instance_valid(backgrounds.get("service_hall")):
		return
	var shot: Dictionary = shots[shot_index]
	var mode: String = shot.camera[aspect]
	var actors: Array = shot.actors
	var focus_x := _focus_x(shot)
	var zoom := 2 if mode == "insert" or mode == "reaction" else 1
	var source_width := width / zoom
	var source_height := height / zoom
	var top := 30 if aspect == "portrait" else 126
	if zoom == 2:
		top = 152 if aspect == "portrait" else 179
	var center := focus_x
	if mode == "establish" or (mode == "action" and actors.size() > 1):
		var actor_min := 560
		var actor_max := 0
		for actor: Dictionary in actors:
			var position := _actor_x(actor, shot)
			actor_min = mini(actor_min, position)
			actor_max = maxi(actor_max, position)
		center = clampi(focus_x, actor_max - source_width / 2 + 20, actor_min + source_width / 2 - 20) if actor_max - actor_min + 40 <= source_width else focus_x
	var left := clampi(center - source_width / 2, 0, 560 - source_width)
	var crop := Rect2(left, top, source_width, source_height)
	draw_texture_rect_region(backgrounds[shot.set_id], Rect2(0, 0, width, height), crop)
	camera_origin = Vector2(-left * zoom, -top * zoom)
	camera_zoom = zoom
	_world_transform()
	match shot.set_id:
		"duty_station": _duty_station()
		"service_hall": _hall()
		"equipment_room": _equipment()
	for actor: Dictionary in actors:
		_draw_actor(actor, shot)
	if shot.set_id == "service_hall" and frame >= card_use_frame and frame < card_use_frame + 24:
		_card(335, 223, 1)
	draw_set_transform(Vector2.ZERO)

func _focus_x(shot: Dictionary) -> int:
	var key: String = shot.focus
	if PROP_X.has(key):
		return PROP_X[key]
	for actor: Dictionary in shot.actors:
		if actor.id == key:
			return _actor_x(actor, shot)
	return _actor_x(shot.actors[0], shot)

func _actor_x(actor: Dictionary, shot: Dictionary) -> int:
	var fraction := clampf(float(frame - shot.start_frame) / maxf(1, shot.end_frame - shot.start_frame - 1), 0, 1)
	return roundi(lerpf(actor.x_from, actor.x_to, fraction))

func _sprite_key(id: String, action: String, step: int) -> String:
	return "%s:%s:%d" % [id, action, step]

func _draw_actor(actor: Dictionary, shot: Dictionary) -> void:
	var x := _actor_x(actor, shot)
	var action: String = actor.action
	var facing: int = actor.facing
	var step := posmod(int((x - actor.x_from) * facing / 3.0), 6) if action == "walk" else 0
	var body: Texture2D = sprites[_sprite_key(actor.id, action, step)]
	draw_rect(Rect2(x - 12, GROUND - 1, 29, 2), Color("171c29"))
	# Each pose is kept as a whole-body sprite, with the same foot origin.
	var origin := camera_origin + Vector2(x, GROUND - 58) * camera_zoom
	draw_set_transform(origin, 0.0, Vector2(facing * camera_zoom, camera_zoom))
	draw_texture(body, Vector2(-20, 0))
	_world_transform()
	if actor.id == card_owner and action in ["reach", "use"] and frame < card_use_frame + 24 and card_use_frame != CLOSED:
		return
	if actor.id == card_owner and action in ["reach", "use"]:
		_card(x + 17 * facing, GROUND - (29 if action == "use" else 27), facing)

func _world_transform() -> void:
	draw_set_transform(camera_origin, 0.0, Vector2.ONE * camera_zoom)

func _rect(x: int, y: int, w: int, h: int, color: String) -> void:
	draw_rect(Rect2(x, y, w, h), Color(color))

func _card(x: int, y: int, facing: int) -> void:
	var left := x if facing > 0 else x - 7
	_rect(left, y - 2, 8, 5, "171f30")
	_rect(left + 1, y - 1, 6, 3, "e1b482")
	_rect(left + 2, y, 2, 1, "6b775f")

func _label(x: int, y: int, msg: String, color: String, size: int = 8) -> void:
	draw_string(ThemeDB.fallback_font, Vector2(x, y), msg, HORIZONTAL_ALIGNMENT_LEFT, -1, size, Color(color))

func _duty_station() -> void:
	_rect(112, 222, 66, 25, "1d2937")
	_rect(115, 224, 60, 4, "4d6570")
	_rect(113, 245, 8, 7, "202a34")
	_rect(169, 245, 8, 7, "202a34")
	_rect(133, 211, 26, 12, "151d2b")
	_rect(135, 213, 22, 8, "54616a")
	_rect(154, 204, 2, 10, "899294")
	for x in [137, 141, 145, 149]:
		_rect(x, 214, 2, 5, "242d38")
	var calling := frame - radio_frame < 144
	_rect(153, 214, 2, 2, "ef9d63" if calling and frame / 6 % 2 == 0 else "78a095")
	if calling:
		var cycle := 5 + frame / 3 % 5
		for i in range(3):
			_rect(137 + i * 7, 208 - posmod(cycle + i, 4), 3, 1, "d0a076")
	_label(117, 164, "DUTY STATION", "aad1c8")

func _hall() -> void:
	_rect(349, 116, 104, 137, "161d2a")
	_rect(353, 121, 95, 124, "53636e")
	_rect(358, 127, 85, 119, "282331")
	for x in [372, 392, 412, 432]:
		_rect(x, 134, 5, 113, "665160")
	var open_height := clampi((frame - door_frame) * 4, 0, 105) if door_open else 0
	_rect(359, 130, 82, 111 - open_height, "59616a")
	_rect(360, 132, 80, 2, "829092")
	if open_height < 80:
		_rect(395, 139, 4, 101 - open_height, "464c59")
		_rect(366, 143, 19, 13, "333e4b")
		_label(370, 153, "07", "bfc3b6")
	_rect(328, 213, 13, 22, "151d2c")
	_rect(330, 215, 9, 6, "485c66")
	_rect(331, 216, 7, 2, "9bcaae" if card_use_frame != CLOSED else "c29365")
	_rect(333, 224, 5, 2, "657782")
	_rect(389, 111, 23, 4, "302637")
	var fault := frame < 96 or frame - alarm_frame < 156
	_rect(391, 111, 19, 2, "de9471" if fault and frame / 8 % 2 == 0 else "637b7d")

func _equipment() -> void:
	_rect(329, 171, 65, 80, "191d2e")
	_rect(333, 175, 57, 72, "534958")
	_rect(337, 183, 49, 35, "292637")
	_rect(340, 186, 43, 28, "4e6c65")
	if recorder_frame != CLOSED:
		_label(343, 198, "00:01:00", "e6d597")
		_label(343, 208, "NEXT CALL", "a7cabe", 7)
	else:
		_label(344, 199, "REC", "bacdc0")
	for x in [341, 352, 363, 374]:
		_rect(x, 223, 6, 2, "b5856d")
	_rect(340, 231, 37, 1, "302d3e")
