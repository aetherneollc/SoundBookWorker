extends Node2D

## An original, side-view street story. The artwork is drawn on a 320 × 240 grid.
var frame := -1
var pixels: ImageTexture
var background: Image
var portrait := false
var center := 160
var width := 320
var height := 240

const SPORT_STOP := Vector2(141, 189)
const RIDER_WALK_START := 124
const RIDER_WALK_END := 184

## Complete rider pose landmarks in the bike's side view, keyed by frame.
## Hip, neck, helmet, far elbow/hand, near elbow/hand, far knee/boot, near knee/boot.
const RIDER_KEYS := [
	[0,   [-15,-35, -5,-53,  0,-62,  7,-50, 17,-44,  4,-46, 18,-44,  3,-25, 0,-19,  0,-24, -7,-16]],
	[66,  [-15,-35, -5,-53,  0,-62,  7,-50, 17,-44,  4,-46, 18,-44,  3,-25, 0,-19,  0,-24, -7,-16]],
	[74,  [-14,-34, -3,-53,  2,-62,  9,-52, 17,-44,  7,-48, 18,-44,  3,-25, 0,-19,  0,-24, -7,-16]],
	[83,  [-15,-35, -8,-53, -5,-62,  6,-53, 17,-44,  5,-47, 18,-44,  3,-25, 0,-19, -3,-20, -5,-9]],
	[91,  [-15,-35, -8,-54, -4,-63,  6,-53, 17,-44,  5,-47, 18,-44,  3,-25, 0,-19, -6,-18, -6,-2]],
	[100, [-15,-36, -9,-56, -6,-65,  5,-53, 17,-44,  2,-48, 18,-44,  3,-25, 0,-19, -7,-20, -6,-2]],
	[107, [-18,-42,-11,-60, -9,-69,  1,-51, 16,-44, -1,-49, 18,-44, -5,-42, 2,-34, -8,-22, -6,-2]],
	[114, [-23,-43,-19,-63,-17,-72, -7,-53,  7,-42, -5,-48, 18,-44,-33,-40,-21,-43,-13,-24, -6,-2]],
	[116, [-23,-43,-20,-63,-18,-72,-11,-52,  2,-42, -7,-48, 11,-43,-34,-36,-36,-27,-14,-24, -6,-2]],
	[119, [-21,-40,-21,-60,-19,-69,-16,-49, -8,-39,-11,-48,  0,-42,-30,-29,-36,-15,-16,-24, -6,-2]],
	[124, [-19,-34,-17,-54,-14,-63,-22,-45,-20,-36,-10,-45, -9,-36,-21,-24,-24,-14,-16,-23,-14,-14]],
]

func _ready() -> void:
	portrait = OS.get_cmdline_user_args().has("--portrait")
	if portrait:
		width = 180
		height = 320
	var window := get_window()
	window.content_scale_size = Vector2i(width, height)
	window.size = Vector2i(width, height)
	background = _street()
	pixels = ImageTexture.create_from_image(background)
	texture_filter = TEXTURE_FILTER_NEAREST

func _process(_delta: float) -> void:
	frame += 1
	queue_redraw()

func _draw() -> void:
	if pixels == null:
		return
	var shot := 0 if frame < 66 else (1 if frame < 187 else 2)
	center = [159, 151, 194][shot] if portrait else [160, 135, 204][shot]
	var crop_width := float(width) if shot == 0 or portrait else 230.0
	var crop_height := 240.0 * crop_width / float(width)
	var crop := Rect2(center - crop_width / 2.0, 240.0 - crop_height, crop_width, crop_height)
	var y := 46 if portrait else 0
	if portrait:
		_portrait_edges(y)
	draw_texture_rect_region(pixels, Rect2(0, y, width, 240), crop)
	var zoom := float(width) / crop_width
	draw_set_transform(Vector2(0, y) - crop.position * zoom, 0.0, Vector2.ONE * zoom)
	if frame >= 148 and frame < 161:
		_rect(264, 76, 11, 2, "ffeaa9")
	var arrival := clampf(float(frame - 19) / 66.0, 0.0, 1.0)
	var distance := 210.0 * (1.0 - pow(1.0 - arrival, 2.08))
	var sport := SPORT_STOP - Vector2(210 - roundi(distance), 0)
	var braking := frame >= 66 and frame <= 85
	var compressed := frame >= 72 and frame < 82
	_roadster(Vector2(37, 179))
	if frame >= RIDER_WALK_START:
		_walking_rider()
	if frame < 106:
		_headlight(sport)
	_sportbike(sport, distance, braking, compressed, frame < 106)
	if frame < RIDER_WALK_START:
		_draw_rider(sport, _ride_pose(compressed))
	var walk := clampf(float(frame - 224) / 36.0, 0.0, 1.0)
	var friend_x := roundi(lerpf(216.0, 231.0, walk))
	var cup_up := minf(clampf(float(frame - 174) / 10.0, 0.0, 1.0), clampf(float(222 - frame) / 12.0, 0.0, 1.0))
	_friend(friend_x, 177, walk, cup_up)
	if cup_up >= 0.8:
		var rise := (frame / 4) % 8
		_rect(friend_x - 10 + rise % 2, 137 - rise, 2, 1, "edd6ac")
	_cat(234 + clampi((frame - 249) / 3, 0, 8), 177)
	draw_set_transform(Vector2.ZERO)

func _portrait_edges(y: int) -> void:
	var sky_colors := ["343957", "393d61", "40446a", "484a73"]
	for band in range(sky_colors.size()):
		_rect(0, band * 12, width, 12, sky_colors[band])
	for x in [12, 41, 60, 92, 131, 151, 174]:
		_rect(x, 5 + x % 27, 1, 1, "9a96a8")
	_rect(125, 16, 20, 2, "676788")
	_rect(134, 19, 20, 1, "7e7695")
	_rect(0, y + 240, width, height - y - 240, "393a4c")
	_rect(0, y + 257, width, 1, "46485a")
	for x in [16, 75, 137]:
		_rect(x, y + 260, 26, 2, "625c70")
		_rect(x + 9, y + 270, 8, 1, "484859")

func _street() -> Image:
	var img := Image.create(320, 240, false, Image.FORMAT_RGB8)
	img.fill(Color("67658c"))
	for line in range(12):
		_paint(img, 0, line * 10, 320, 10, ["484a73", "51537c", "5d5d87", "696689", "76708e", "857695", "8b7792", "8c778c", "8e7889", "947c8c", "897488", "77657d"][line])
	_paint(img, 3, 45, 58, 2, "7e769e")
	_paint(img, 16, 48, 35, 2, "827b9d")
	_paint(img, 279, 37, 38, 3, "9388a6")
	var rng := RandomNumberGenerator.new()
	rng.seed = 1317
	for index in range(17):
		var bx := index * 20
		var by := rng.randi_range(74, 128)
		_paint(img, bx, by, rng.randi_range(13, 28), 170 - by, "4c4b66")
		for wy in range(by + 8, 149, 10):
			for wx in range(bx + 4, bx + 16, 5):
				if rng.randf() < 0.38:
					_paint(img, wx, wy, 2, 2, "948484")
	_paint(img, 37, 36, 251, 134, "252b3c")
	_paint(img, 39, 39, 247, 119, "686878")
	_paint(img, 43, 46, 239, 30, "797789")
	_paint(img, 43, 46, 239, 3, "92909d")
	for x in [48, 91, 134, 177, 220, 263]:
		_paint(img, x, 49, 1, 25, "626071")
	_paint(img, 31, 70, 261, 28, "272e3b")
	_paint(img, 34, 73, 255, 6, "416d65")
	_paint(img, 34, 79, 255, 13, "f6deaa")
	_paint(img, 34, 92, 255, 3, "b08251")
	_paint(img, 50, 98, 222, 68, "504841")
	_paint(img, 55, 102, 212, 62, "edcc85")
	_paint(img, 58, 105, 207, 6, "ffedb7")
	for x in range(61, 260, 31):
		_paint(img, x, 128, 26, 3, "a58f66")
		_paint(img, x, 138, 26, 2, "a58f66")
		_paint(img, x, 148, 26, 3, "a58f66")
		for shelf_y in [123, 134, 144]:
			for item_x in range(x + 1, x + 24, 4):
				_paint(img, item_x, shelf_y, 3, rng.randi_range(2, 5), ["b3a07a", "b69a6b", "af9275", "d4b682"][rng.randi_range(0, 3)])
	_paint(img, 166, 98, 37, 64, "fff1b0")
	_paint(img, 170, 105, 30, 55, "dec180")
	_paint(img, 173, 110, 24, 48, "b99e6b")
	_paint(img, 174, 111, 22, 15, "e1c58e")
	_paint(img, 194, 127, 2, 10, "fff0bf")
	for x in [56, 101, 142, 166, 201, 239, 265]:
		_paint(img, x, 99, 2, 65, "776c55")
		_paint(img, x + 2, 99, 1, 65, "ccb185")
	_paint(img, 58, 113, 106, 1, "f4dfa7")
	_paint(img, 206, 113, 60, 1, "f4dfa7")
	_paint(img, 0, 165, 320, 17, "746c75")
	_paint(img, 45, 165, 229, 2, "ad936e")
	_paint(img, 73, 168, 177, 2, "8b7772")
	_paint(img, 0, 181, 320, 3, "373541")
	_paint(img, 0, 184, 320, 4, "676273")
	_paint(img, 0, 188, 320, 52, "393a4c")
	_paint(img, 0, 196, 320, 1, "4a485a")
	_paint(img, 25, 217, 46, 2, "666075")
	_paint(img, 141, 217, 38, 2, "666075")
	_paint(img, 249, 217, 41, 2, "666075")
	for _dot in range(210):
		var x := rng.randi_range(0, 318)
		var y := rng.randi_range(191, 237)
		_paint(img, x, y, rng.randi_range(1, 2), 1, "414253" if y % 2 == 0 else "363747")
	for y in range(190, 216, 3):
		var x := rng.randi_range(123, 201)
		_paint(img, x, y, rng.randi_range(6, 33), 1, "554957")
	_paint(img, 35, 155, 8, 10, "4a4b57")
	_paint(img, 273, 149, 9, 16, "4c4e58")
	_paint(img, 275, 148, 5, 3, "567268")
	_paint(img, 258, 80, 18, 8, "ac865d")
	_paint(img, 261, 82, 12, 4, "edc991")
	# Hand-drawn sign lettering, kept on the same pixel grid.
	var letters := ["101/111/111/111/101", "111/010/010/010/111", "110/101/101/101/110", "111/100/111/001/111", "111/010/010/010/010", "111/101/101/101/111", "110/101/110/100/100"]
	for i in range(letters.size()):
		var rows: PackedStringArray = letters[i].split("/")
		for yy in range(rows.size()):
			for xx in range(3):
				if rows[yy][xx] == "1":
					_paint(img, 171 + 9 * i + 2 * xx, 80 + 2 * yy, 2, 2, "4b554d")
	return img

func _friend(x: int, ground: int, travel: float, cup_up: float) -> void:
	var walking := travel > 0.0 and travel < 1.0
	var step := sin(float(frame - 224) * TAU / 24.0) if walking else 0.0
	var bounce := -roundi(absf(step))
	var origin := Vector2(x, ground + bounce)
	var leading := Vector2(-3 + roundi(5.0 * step), -2 - maxi(0, roundi(3.0 * step)))
	var trailing := Vector2(3 - roundi(5.0 * step), -2 - maxi(0, roundi(-3.0 * step)))
	_leg(origin, Vector2(3,-19), Vector2(3,-11), trailing, false)
	_part(origin, "27323e", [-8,-33, -2,-36, 2,-36, 8,-31, 9,-20, 6,-16, -6,-16, -9,-20])
	_part(origin, "557670", [-7,-32, -1,-35, 3,-34, 6,-31, 6,-20, 3,-18, -6,-18, -7,-22])
	_part(origin, "779585", [-6,-32, -2,-34, 1,-33, -1,-28, -4,-20, -6,-20])
	_stroke(origin, Vector2(1,-32), Vector2(1,-19), "394c50", 1.0)
	_stroke(origin, Vector2(3,-26), Vector2(6,-26), "a1a88c", 1.0)
	_leg(origin, Vector2(-2,-19), Vector2(-3,-11), leading, true)
	_part(origin, "694b45", [-2,-39, 2,-40, 4,-36, 2,-34, -2,-35])
	_part(origin, "2c2a36", [-7,-44, -5,-48, -2,-50, 4,-49, 8,-45, 7,-40, 5,-37, -3,-38, -7,-41])
	_part(origin, "bc8a72", [-6,-44, -2,-46, 4,-44, 5,-39, 2,-36, -3,-37, -6,-40])
	_part(origin, "d6a58a", [-6,-43, -2,-44, 0,-43, -2,-41, -2,-38, -4,-38, -6,-40])
	_part(origin, "463944", [-7,-44, -6,-47, -2,-49, 3,-48, 6,-45, 6,-41, 4,-42, 3,-45, -1,-45, -3,-44])
	_stroke(origin, Vector2(-5,-42), Vector2(-3,-42), "413440", 1.0)
	_stroke(origin, Vector2(-7,-40), Vector2(-5,-40), "d9a88c", 1.0)
	var elbow := Vector2(-9, -22) + Vector2(roundi(3.0 * step), 0)
	var hand := Vector2(-9, -16).lerp(Vector2(-9,-36), cup_up).round()
	_stroke(origin, Vector2(-5,-30), elbow, "303945", 7.0)
	_stroke(origin, elbow, hand, "303945", 6.0)
	_stroke(origin, Vector2(-5,-30), elbow, "66877e", 4.0)
	_stroke(origin, elbow, hand, "7b9b8b", 3.0)
	_part(origin + hand, "9b7064", [-2,-2, 2,-2, 2,2, -2,2])
	_part(origin + hand, "e9c791", [-4,-5, 1,-5, 0,1, -3,1])
	_stroke(origin + hand, Vector2(-4,-5), Vector2(1,-5), "fff0bd", 1.0)

func _part(origin: Vector2, tint: String, coordinates: Array) -> void:
	var points := PackedVector2Array()
	for i in range(0, coordinates.size(), 2):
		points.append(origin + Vector2(coordinates[i], coordinates[i + 1]))
	draw_colored_polygon(points, Color(tint))

func _stroke(origin: Vector2, a: Vector2, b: Vector2, tint: String, weight: float) -> void:
	draw_line(origin + a, origin + b, Color(tint), weight, false)

func _wheel(origin: Vector2, offset_x: int, radius: int, distance: float, rim: String) -> void:
	var hub := origin + Vector2(offset_x, -radius)
	draw_circle(hub, radius, Color("22232d"), true, -1.0, false)
	draw_circle(hub + Vector2(0, -1), radius - 2, Color("333847"), true, -1.0, false)
	draw_circle(hub, radius - 4, Color(rim), true, -1.0, false)
	draw_circle(hub, radius - 5, Color("282b37"), true, -1.0, false)
	for spoke in range(5):
		var angle := TAU * float(spoke) / 5.0 + distance / float(radius)
		var end := (Vector2.from_angle(angle) * (radius - 5)).round()
		draw_line(hub, hub + end, Color("737887"), 1.0, false)
	_rect(roundi(hub.x) - 1, roundi(hub.y) - 1, 3, 3, "ab9fa3")

func _headlight(origin: Vector2) -> void:
	var strength := 0.18 if frame < 84 else 0.11
	var light := PackedVector2Array([origin + Vector2(35, -24), origin + Vector2(106, -6),
		origin + Vector2(94, 2), origin + Vector2(46, -13)])
	draw_colored_polygon(light, Color(0.98, 0.76, 0.42, strength))

func _sportbike(origin: Vector2, distance: float, braking: bool, compressed: bool, lit: bool) -> void:
	_rect(roundi(origin.x) - 41, roundi(origin.y), 82, 3, "34323e")
	_wheel(origin, -29, 12, distance, "8a514a")
	_wheel(origin, 31, 11, distance, "a45d50")
	var sag := 1 if compressed else 0
	var body := origin + Vector2(0, sag)
	if frame >= 100:
		_stroke(body, Vector2(-9,-13), Vector2(-15,-1), "55505c", 2.0)
		_stroke(body, Vector2(-16,-1), Vector2(-13,-1), "8c8083", 1.0)
	# Swingarm and fork run all the way to their respective axles.
	_stroke(origin, Vector2(-29, -12), Vector2(-4, -18), "2b2d3a", 5.0)
	_stroke(origin, Vector2(-28, -13), Vector2(-5, -19), "697381", 2.0)
	_stroke(body, Vector2(20, -37), Vector2(31, -11 - sag), "777a85", 5.0)
	_stroke(body, Vector2(21, -36), Vector2(31, -13 - sag), "d2a477", 2.0)
	_stroke(body, Vector2(26, -23), Vector2(31, -12 - sag), "b0a4a2", 2.0)
	_part(body, "272a36", [-14,-29, 12,-36, 20,-33, 12,-16, -4,-13, -13,-19])
	_part(body, "777985", [-9,-26, 4,-29, 11,-22, 6,-13, -5,-14, -11,-18])
	_part(body, "484e5c", [-7,-24, 5,-25, 8,-22, 3,-17, -8,-18])
	_stroke(body, Vector2(-8,-22), Vector2(5,-23), "929194", 1.0)
	_stroke(body, Vector2(-8,-20), Vector2(3,-21), "606675", 1.0)
	# Upswept tail and stepped saddle.
	_part(body, "2c2834", [-43,-40, -33,-42, -24,-40, -14,-35, -4,-34, 0,-29, -24,-28, -35,-32, -42,-36])
	_part(body, "ae433d", [-42,-39, -33,-41, -28,-39, -22,-35, -31,-34, -41,-36])
	_part(body, "ed7654", [-41,-39, -33,-40, -29,-39, -28,-37, -37,-38])
	_part(body, "323644", [-33,-35, -23,-35, -15,-34, -3,-34, 2,-32, -1,-29, -16,-30, -24,-31, -32,-32])
	_stroke(body, Vector2(-27,-34), Vector2(-6,-33), "64626c", 1.0)
	_stroke(body, Vector2(-42,-37), Vector2(-39,-35), "fb674e" if braking else "c25248", 2.0)
	# Tank, windscreen, bar and shaped front fairing.
	_part(body, "392d39", [-8,-33, -4,-40, 5,-44, 13,-44, 20,-40, 21,-35, 14,-30, 2,-28])
	_part(body, "df654c", [-7,-34, -3,-39, 5,-43, 12,-43, 18,-40, 19,-37, 13,-34, 5,-34, -2,-31])
	_part(body, "f29668", [0,-39, 6,-42, 12,-42, 16,-40, 11,-40, 6,-39, 3,-37])
	_part(body, "9b413d", [-6,-33, 3,-35, 13,-35, 18,-38, 17,-34, 11,-31, 2,-30])
	_part(body, "343343", [15,-42, 22,-46, 28,-46, 37,-41, 34,-35, 27,-35, 23,-37])
	_part(body, "627987", [21,-43, 24,-45, 28,-45, 32,-42, 27,-43])
	_stroke(body, Vector2(18,-44), Vector2(22,-46), "272936", 3.0)
	_stroke(body, Vector2(18,-44), Vector2(22,-45), "a6a0a2", 1.0)
	_part(body, "502e37", [16,-36, 24,-42, 35,-41, 39,-37, 36,-31, 24,-28, 18,-21, 10,-13, -6,-12, -9,-16, -5,-22, 6,-27])
	_part(body, "c64c40", [16,-35, 24,-41, 35,-40, 38,-37, 35,-33, 25,-31, 18,-25, 14,-20, 4,-16, -5,-16, -3,-20, 6,-27])
	_part(body, "f28b60", [19,-35, 24,-39, 33,-39, 37,-37, 30,-36, 25,-34, 18,-32, 12,-29])
	_part(body, "814044", [10,-24, 17,-25, 12,-20, 4,-16, -4,-16, 1,-19])
	_stroke(body, Vector2(9,-29), Vector2(17,-31), "3d3441", 1.0)
	_stroke(body, Vector2(9,-27), Vector2(15,-28), "523340", 1.0)
	_stroke(body, Vector2(32,-37), Vector2(37,-37), "ffe6a2" if lit else "998790", 2.0)
	_part(body, "773d40", [22,-19, 26,-23, 34,-23, 39,-19, 40,-16, 35,-19, 28,-20])
	_stroke(body, Vector2(26,-21), Vector2(35,-21), "cb6a53", 1.0)
	# The near-side exhaust and peg sit in front of the swingarm.
	_part(body, "323747", [-26,-15, -16,-12, -7,-13, -4,-11, -10,-8, -29,-11, -33,-14])
	_part(body, "858994", [-30,-14, -25,-14, -13,-11, -10,-10, -28,-11])
	_stroke(body, Vector2(-28,-13), Vector2(-17,-11), "c0aaa8", 1.0)
	_stroke(body, Vector2(-8,-16), Vector2(-3,-16), "8e8388", 2.0)

func _roadster(origin: Vector2) -> void:
	_rect(roundi(origin.x) - 34, roundi(origin.y), 70, 3, "3b3540")
	_wheel(origin, -24, 10, 0.0, "81888d")
	_wheel(origin, 25, 10, 0.0, "929496")
	_stroke(origin, Vector2(-24,-10), Vector2(-6,-12), "636b7a", 3.0)
	_stroke(origin, Vector2(13,-31), Vector2(25,-10), "ada8a2", 3.0)
	_stroke(origin, Vector2(15,-30), Vector2(25,-12), "677e82", 1.0)
	_stroke(origin, Vector2(-14,-25), Vector2(-21,-12), "6b8589", 2.0)
	_part(origin, "384250", [-15,-26, 10,-30, 13,-26, 8,-13, -1,-9, -13,-17])
	_part(origin, "84878e", [-5,-26, 3,-25, 8,-22, 6,-17, 3,-12, -7,-12, -11,-17, -10,-22])
	_stroke(origin, Vector2(-10,-22), Vector2(5,-22), "b4a8a2", 1.0)
	_stroke(origin, Vector2(-9,-19), Vector2(4,-19), "484e59", 1.0)
	_stroke(origin, Vector2(-7,-16), Vector2(3,-16), "72747b", 1.0)
	_part(origin, "444052", [-31,-25, -27,-28, -16,-28, -7,-27, -4,-25, -10,-22, -27,-22])
	_part(origin, "9b725d", [-30,-25, -26,-27, -16,-27, -9,-26, -10,-24, -27,-24])
	_part(origin, "426269", [-9,-28, -3,-32, 7,-34, 13,-32, 13,-28, 9,-25, -3,-24])
	_part(origin, "90a295", [-7,-28, -2,-31, 6,-33, 11,-31, 10,-29, 0,-29, -5,-27])
	_stroke(origin, Vector2(-4,-27), Vector2(9,-29), "d0b580", 1.0)
	_part(origin, "626c7d", [-32,-16, -25,-18, -19,-17, -14,-13, -18,-14, -25,-15, -31,-13])
	_part(origin, "506a75", [16,-16, 21,-19, 28,-19, 34,-14, 30,-14, 26,-17, 21,-17])
	_stroke(origin, Vector2(13,-30), Vector2(12,-39), "b3a3a1", 2.0)
	_stroke(origin, Vector2(9,-39), Vector2(15,-39), "323444", 2.0)
	_stroke(origin, Vector2(15,-38), Vector2(19,-43), "868998", 1.0)
	_stroke(origin, Vector2(18,-43), Vector2(23,-43), "c0a7a2", 2.0)
	_part(origin, "4c5966", [16,-34, 22,-34, 24,-31, 23,-27, 17,-27, 15,-30])
	_stroke(origin, Vector2(22,-32), Vector2(23,-28), "d5c69b", 1.0)
	_stroke(origin, Vector2(-30,-9), Vector2(1,-10), "3d4857", 5.0)
	_stroke(origin, Vector2(-29,-10), Vector2(-5,-11), "b0a3a7", 2.0)
	_stroke(origin, Vector2(0,-12), Vector2(9,-19), "95949b", 2.0)
	_stroke(origin, Vector2(-31,-24), Vector2(-28,-24), "b96558", 2.0)

func _ride_pose(compressed: bool) -> PackedVector2Array:
	var previous: Array = RIDER_KEYS[0]
	var following: Array = RIDER_KEYS[-1]
	for key in RIDER_KEYS:
		if key[0] > frame:
			following = key
			break
		previous = key
	var blend := clampf(float(frame - previous[0]) / maxf(1.0, following[0] - previous[0]), 0.0, 1.0)
	var points := PackedVector2Array()
	for index in range(0, previous[1].size(), 2):
		var start := Vector2(previous[1][index], previous[1][index + 1])
		var end := Vector2(following[1][index], following[1][index + 1])
		points.append(start.lerp(end, blend).round() + Vector2(0, 1 if compressed else 0))
	return points

func _walking_rider() -> void:
	var elapsed := clampi(frame - RIDER_WALK_START, 0, RIDER_WALK_END - RIDER_WALK_START)
	var step := floori(float(elapsed) / 10.0)
	var progress := float(elapsed % 10) / 10.0
	var walk_start := Vector2(SPORT_STOP.x - 19, 177)
	var root := walk_start + Vector2(roundi(float(elapsed) * 1.23), 0)
	var support := Vector2(roundi(float(step) * 12.3) + 3, -2)
	var forward := support + Vector2(roundi(lerpf(-12.3, 12.3, progress)), -roundi(5.0 * sin(PI * progress)))
	# Foot positions are calculated in the street's coordinates. Only the swing
	# foot moves during its step, even as the rider moves forward.
	var near_foot := walk_start + (support if step % 2 == 0 else forward) - root
	var far_foot := walk_start + (forward if step % 2 == 0 else support) - root
	var bounce := -roundi(sin(PI * progress) * 1.0)
	var hip := Vector2(0, -22 + bounce)
	var neck := Vector2(2, -41 + bounce)
	var swing := roundi(cos(PI * progress) * 4.0)
	swing *= 1 if step % 2 == 0 else -1
	if frame >= RIDER_WALK_END:
		near_foot = Vector2(3, -2)
		far_foot = Vector2(-4, -2)
		swing = 0
	_draw_rider(root, PackedVector2Array([
		hip, neck, neck + Vector2(3,-9),
		neck + Vector2(-swing,-2) + Vector2(-2,11), neck + Vector2(-swing,19),
		neck + Vector2(swing,10), neck + Vector2(swing + 3,19),
		(hip.lerp(far_foot, 0.51) + Vector2(2,0)).round(), far_foot,
		(hip.lerp(near_foot, 0.51) + Vector2(2,0)).round(), near_foot,
	]))

func _leg(origin: Vector2, hip: Vector2, knee: Vector2, ankle: Vector2, near: bool) -> void:
	var fill := "505363" if near else "343746"
	var seam := "676b77" if near else "454958"
	_stroke(origin, hip, knee, "262836", 8.0 if near else 7.0)
	_stroke(origin, knee, ankle, "292b39", 7.0 if near else 6.0)
	_stroke(origin, hip, knee, fill, 5.0)
	_stroke(origin, knee, ankle, fill, 4.0)
	_stroke(origin, knee + Vector2(1,-1), ankle + Vector2(1,-2), seam, 1.0)
	_part(origin + ankle, "252632", [-4,-3, 1,-3, 3,-1, 7,-1, 7,2, -4,2])
	_stroke(origin + ankle, Vector2(-3,1), Vector2(6,1), "a79081" if near else "706775", 1.0)

func _rider_arm(origin: Vector2, neck: Vector2, elbow: Vector2, hand: Vector2, near: bool) -> void:
	var color := "aa584d" if near else "713f48"
	_stroke(origin, neck + Vector2(0,3), elbow, "292835", 8.0)
	_stroke(origin, elbow, hand, "292835", 6.0)
	draw_circle(origin + elbow, 3.0, Color(color), true, -1.0, false)
	_stroke(origin, neck + Vector2(1,3), elbow, color, 5.0)
	_stroke(origin, elbow, hand, color, 4.0)
	if near:
		_stroke(origin, neck + Vector2(2,2), elbow + Vector2(1,-1), "d88861", 1.0)
	_part(origin + hand, "38313a", [-2,-2, 2,-2, 3,0, 2,2, -2,2])
	_stroke(origin + hand, Vector2(-1,-1), Vector2(2,-1), "a47872", 1.0)

func _draw_rider(origin: Vector2, pose: PackedVector2Array) -> void:
	var hip := pose[0]
	var neck := pose[1]
	var head := pose[2]
	_leg(origin, hip + Vector2(2,0), pose[7], pose[8], false)
	_rider_arm(origin, neck + Vector2(2,0), pose[3], pose[4], false)
	draw_colored_polygon(PackedVector2Array([
		origin + hip + Vector2(-6,2), origin + neck + Vector2(-7,0),
		origin + neck + Vector2(-1,-4), origin + neck + Vector2(6,-2),
		origin + neck + Vector2(7,5), origin + hip + Vector2(6,-1),
		origin + hip + Vector2(4,4),
	]), Color("2b2836"))
	draw_colored_polygon(PackedVector2Array([
		origin + hip + Vector2(-4,1), origin + neck + Vector2(-5,0),
		origin + neck + Vector2(-1,-3), origin + neck + Vector2(5,-1),
		origin + neck + Vector2(4,5), origin + hip + Vector2(3,2),
	]), Color("a9564c"))
	_stroke(origin, neck + Vector2(-4,1), hip + Vector2(-2,0), "c97b5d", 2.0)
	_stroke(origin, neck + Vector2(2,0), hip + Vector2(3,2), "733f49", 1.0)
	_leg(origin, hip, pose[9], pose[10], true)
	_rider_arm(origin, neck, pose[5], pose[6], true)
	# The visor, lower chin bar and shell are separate readable regions.
	var helmet := origin + head
	_part(helmet, "282936", [-8,1, -8,-5, -4,-9, 4,-9, 8,-6, 9,-2, 8,4, 4,7, -3,6, -7,4])
	_part(helmet, "d88c61", [-7,-1, -6,-5, -3,-8, 3,-8, 6,-6, 5,-4, 2,-4, 1,1, -3,3, -6,2])
	_part(helmet, "e6b088", [-5,-5, -3,-7, 2,-7, 4,-6, 1,-5, -2,-5])
	_part(helmet, "6f8590", [2,-4, 6,-5, 8,-3, 8,0, 5,1, 2,0])
	_stroke(helmet, Vector2(4,-3), Vector2(7,-2), "a2adad", 1.0)
	_part(helmet, "a65c55", [0,3, 7,1, 8,3, 4,6, -2,5])
	_stroke(helmet, Vector2(1,4), Vector2(5,3), "daa47d", 1.0)

func _cat(x: int, y: int) -> void:
	_rect(x - 1, y, 13, 2, "4c424c")
	_rect(x, y - 6, 8, 6, "c8b49f")
	_rect(x + 2, y - 9, 6, 5, "e5d0b4")
	_rect(x + 2, y - 11, 2, 3, "dbbda5")
	_rect(x + 6, y - 10, 2, 2, "dbbda5")
	_rect(x + 6, y - 7, 1, 1, "51434a")
	_rect(x + 7, y - 3 - frame / 12 % 2, 4, 2, "af968b")

func _rect(x: int, y: int, w: int, h: int, hex: String) -> void:
	draw_rect(Rect2(x, y, w, h), Color(hex))

func _paint(img: Image, x: int, y: int, w: int, h: int, hex: String) -> void:
	img.fill_rect(Rect2i(x, y, w, h).intersection(Rect2i(0, 0, 320, 240)), Color(hex))
