extends Node2D

## A tiny deterministic pixel-art story fixture for the first Godot prototype.
## One timeline tick is one video frame. Rendering stays on a 320x180 canvas.

const LOGICAL_SIZE := Vector2(320, 180)
const FPS := 24
const DURATION_FRAMES := 240

var frame_index := 0
var elapsed := 0.0
var door_open := false
var card_transferred := false
var card_used := false

func _ready() -> void:
	get_window().size = Vector2i(1280, 720)
	get_window().content_scale_factor = 1.0
	RenderingServer.set_default_clear_color(Color("090e14"))
	set_process(true)

func _process(delta: float) -> void:
	if frame_index >= DURATION_FRAMES:
		get_tree().quit()
		return
	frame_index += 1
	elapsed = float(frame_index) / FPS
	card_transferred = frame_index >= 100
	card_used = frame_index >= 156
	door_open = frame_index >= 157
	queue_redraw()

func _draw() -> void:
	var scale_factor := 1.0
	var camera_target := Vector2(160, 90)
	if frame_index >= 80 and frame_index < 160:
		scale_factor = 1.25
		camera_target = Vector2(153, 94)
	elif frame_index >= 160:
		scale_factor = 2.1
		camera_target = Vector2(239, 86)
	draw_set_transform(Vector2(160, 90) - camera_target * scale_factor, 0.0, Vector2.ONE * scale_factor)
	_draw_hall()
	_draw_character(Vector2(105, 123), Color("79a6c8"), 0)
	_draw_character(Vector2(169 if not card_transferred else 216 if frame_index >= 160 else 162, 123), Color("c47855"), 1)
	_draw_access_card()
	draw_set_transform(Vector2.ZERO)
	_draw_captions()

func _draw_hall() -> void:
	draw_rect(Rect2(Vector2.ZERO, LOGICAL_SIZE), Color("111b26"))
	draw_rect(Rect2(0, 0, 320, 112), Color("1a2935"))
	for x in range(0, 320, 32):
		draw_rect(Rect2(x, 26, 29, 2), Color("273744"))
		draw_rect(Rect2(x + 4, 30, 2, 74), Color("24313b"))
	draw_rect(Rect2(0, 105, 320, 12), Color("24323a"))
	draw_rect(Rect2(0, 117, 320, 63), Color("303238"))
	for x in range(-4, 324, 24):
		draw_rect(Rect2(x, 151, 14, 1), Color("48454a"))
	_draw_door()
	_draw_card_reader()

func _draw_door() -> void:
	var door_color := Color("4d5559") if not door_open else Color("283940")
	draw_rect(Rect2(247, 43, 53, 73), Color("0a1117"))
	draw_rect(Rect2(250, 46, 45, 70), door_color)
	if not door_open:
		draw_rect(Rect2(256, 52, 33, 3), Color("687378"))
		draw_rect(Rect2(256, 60, 3, 47), Color("667177"))
		draw_rect(Rect2(282, 78, 3, 4), Color("e0bd70"))
	else:
		draw_rect(Rect2(256, 50, 30, 60), Color("17272b"))
		draw_rect(Rect2(263, 53, 2, 51), Color("607364"))

func _draw_card_reader() -> void:
	var signal_color := Color("74e39d") if door_open else Color("e1bc62")
	draw_rect(Rect2(235, 76, 8, 20), Color("202b33"))
	draw_rect(Rect2(237, 79, 4, 3), signal_color)
	if not card_used and frame_index >= 32 and int(frame_index / 8) % 2 == 0:
		draw_rect(Rect2(236, 70, 5, 2), Color("e1bc62"))

func _draw_character(origin: Vector2, coat: Color, variant: int) -> void:
	var step := int(frame_index / 4) % 2
	var bob := step if frame_index >= 42 and frame_index < 88 else 0
	var x := int(origin.x)
	var y := int(origin.y) - bob
	draw_rect(Rect2(x + 5, y - 38, 12, 12), Color("d1a27d"))
	draw_rect(Rect2(x + 4, y - 40, 14, 5), Color("30323b"))
	draw_rect(Rect2(x + 3, y - 26, 17, 21), coat)
	draw_rect(Rect2(x + 1, y - 24, 4, 14), coat.darkened(0.12))
	draw_rect(Rect2(x + 19, y - 23, 4, 15), coat.lightened(0.08))
	var leg_offset := 2 if frame_index >= 42 and frame_index < 88 and step == 1 else 0
	draw_rect(Rect2(x + 5, y - 5, 5, 5 + leg_offset), Color("252936"))
	draw_rect(Rect2(x + 13, y - 5, 5, 5 + (2 - leg_offset)), Color("252936"))
	if variant == 0 and not card_transferred:
		draw_rect(Rect2(x + 22, y - 20, 11, 3), Color("d1a27d"))
	if variant == 1 and card_transferred:
		draw_rect(Rect2(x - 7, y - 20, 11, 3), Color("d1a27d"))

func _draw_access_card() -> void:
	if card_used:
		return
	var card_position := Vector2(137, 101) if not card_transferred else Vector2(228, 89)
	if card_used:
		card_position = Vector2(235, 85)
	if frame_index < 100:
		card_position = Vector2(137 + int(frame_index / 10) % 3, 101)
	draw_rect(Rect2(card_position, Vector2(7, 5)), Color("9bc6d2"))
	draw_rect(Rect2(card_position + Vector2(1, 1), Vector2(2, 1)), Color("e5e0bd"))

func _draw_captions() -> void:
	# The prototype uses a bitmap-style English cue. CJK subtitles are added in
	# the next stage with the shared subtitle renderer and a bundled CJK font.
	var cue := "RADIO: HELP..." if frame_index < 75 else "ACCESS LOG: NO OCCUPANCY"
	if frame_index >= 144:
		cue = "THE CALL CAME FROM INSIDE."
	draw_rect(Rect2(20, 157, 280, 13), Color(0.02, 0.03, 0.04, 0.88))
	draw_string(ThemeDB.fallback_font, Vector2(25, 167), cue, HORIZONTAL_ALIGNMENT_LEFT, -1, 8, Color("f4ebcf"))
