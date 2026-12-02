extends RefCounted

const GROUND := 252
const SIZE := Vector2i(560, 360)
const BODY := Vector2i(40, 60)
const INK := "151b27"

static func room(set_id: String) -> ImageTexture:
	var equipment := set_id == "equipment_room"
	var station := set_id == "duty_station"
	var palette := {
		"dark": Color("171c31") if equipment else Color("171e2a"),
		"wall": Color("2e314a") if equipment else Color("2a3643"),
		"inner": Color("424359") if equipment else Color("3a4b55"),
		"glow": Color("bf8472") if equipment else Color("75a49b"),
		"metal": Color("676478") if equipment else Color("5d7276")
	}
	var img := Image.create(SIZE.x, SIZE.y, false, Image.FORMAT_RGB8)
	img.fill(palette.dark)
	for y in range(0, GROUND, 4):
		var amount := clampf(1.0 - absf(y - 173.0) / 145.0, 0, 1)
		box(img, 0, y, 560, 4, palette.dark.lerp(palette.wall, amount))
	for x in range(28, 540, 86):
		box(img, x, 105, 75, 133, palette.dark)
		box(img, x + 3, 107, 69, 127, palette.wall)
		box(img, x + 5, 108, 65, 2, palette.inner)
		box(img, x + 5, 228, 65, 3, palette.inner)
		for vent in range(4):
			box(img, x + 8, 200 + vent * 5, 22, 2, palette.dark)
			box(img, x + 8, 202 + vent * 5, 22, 1, palette.inner)
		box(img, x + 45, 216, 13, 1, palette.glow.darkened(0.35))
	for y in [73, 85, 239]:
		box(img, 0, y, 560, 5, palette.dark.darkened(0.22))
		box(img, 0, y + 1, 560, 1, palette.metal.darkened(0.45))
	for x in range(54, 540, 98):
		box(img, x, 95, 24, 6, palette.dark)
		box(img, x + 2, 96, 20, 2, palette.glow)
		box(img, x + 6, 99, 12, 1, palette.inner)
	box(img, 0, GROUND - 4, 560, 4, palette.inner)
	box(img, 0, GROUND, 560, 3, palette.dark)
	box(img, 0, GROUND + 3, 560, 105, palette.wall.darkened(0.22))
	var rng := RandomNumberGenerator.new()
	rng.seed = 2141
	for y in [261, 276, 303, 333]:
		box(img, 0, y, 560, 2, palette.dark)
		for x in range(rng.randi_range(0, 42), 550, 62):
			box(img, x, y + 2, 24, 1, palette.inner.darkened(0.22))
	for i in range(275):
		var x := rng.randi_range(0, 556)
		var y := rng.randi_range(258, 357)
		box(img, x, y, rng.randi_range(1, 4), 1, palette.wall.darkened(0.09))
	for x in range(20, 540, 33):
		box(img, x, 283, 18, 1, Color("836f57").darkened(0.25))
	if station:
		box(img, 98, 147, 105, 49, palette.dark)
		box(img, 102, 150, 97, 43, Color("41656c"))
		for x in range(107, 160, 8):
			box(img, x, 163, 1, 24, palette.inner)
		box(img, 109, 177, 70, 2, palette.glow)
		for x in [167, 178, 189]:
			box(img, x, 155, 4, 3, palette.glow)
	if equipment:
		for x in [53, 116, 184, 414, 475]:
			box(img, x, 117, 48, 127, palette.dark)
			box(img, x + 3, 123, 42, 116, palette.inner)
			for y in range(130, 225, 16):
				box(img, x + 5, y, 38, 11, palette.wall)
				box(img, x + 28, y + 3, 4, 2, palette.glow)
				box(img, x + 35, y + 3, 2, 2, Color("705571"))
	return ImageTexture.create_from_image(img)

static func character(id: String, pose: String, subframe: int) -> ImageTexture:
	var img := Image.create(BODY.x, BODY.y, false, Image.FORMAT_RGBA8)
	var linlan := id == "linlan"
	var ink := Color(INK)
	var coat := Color("517f89") if linlan else Color("97623f")
	var light := Color("89acac") if linlan else Color("d19758")
	var dark := Color("344d5c") if linlan else Color("61463c")
	var skin := Color("ce9c85") if linlan else Color("d6a279")
	var hair := Color("2d2635") if linlan else Color("40323a")
	var step: int = [-5, -3, 2, 5, 3, -2][subframe % 6] if pose == "walk" else 0
	var bob := 1 if pose == "walk" and subframe % 3 == 1 else 0
	var head_y := 9 + bob - (1 if pose == "react" else 0)
	var front_foot := Vector2i(23 + step, 55)
	var rear_foot := Vector2i(16 - step, 55)
	line(img, Vector2i(18, 39 + bob), rear_foot, dark.darkened(0.26), 5)
	line(img, Vector2i(23, 39 + bob), front_foot, ink, 6)
	line(img, Vector2i(23, 39 + bob), front_foot - Vector2i(0, 2), Color("454955"), 4)
	box(img, rear_foot.x - 3, 55, 8, 3, ink)
	box(img, front_foot.x - 3, 55, 9, 3, ink)
	box(img, front_foot.x - 2, 56, 7, 1, Color("7c8086"))
	box(img, 15, 38 + bob, 13, 6, ink)
	box(img, 12, 25 + bob, 18, 16, ink)
	box(img, 14, 26 + bob, 14, 13, coat)
	box(img, 14, 27 + bob, 3, 12, dark)
	box(img, 16, 26 + bob, 7, 2, light)
	box(img, 22, 28 + bob, 1, 12, dark)
	box(img, 24, 31 + bob, 3, 2, light)
	box(img, 15, 35 + bob, 5, 1, light.darkened(0.2))
	box(img, 19, 22 + bob, 5, 4, skin.darkened(0.24))
	box(img, 16, head_y, 10, 15, ink)
	box(img, 14, head_y + 2, 14, 11, ink)
	box(img, 17, head_y + 5, 10, 10, skin)
	box(img, 24, head_y + 9, 5, 4, skin)
	box(img, 16, head_y + 2, 11, 5, hair)
	box(img, 16, head_y + 1, 7, 2, hair.lightened(0.18))
	box(img, 15, head_y + 4, 5, 10 if linlan else 5, hair)
	box(img, 24, head_y + 8, 2, 1, ink)
	box(img, 25, head_y + 13, 2, 1, skin.darkened(0.26))
	if pose == "turn":
		box(img, 20, head_y + 7, 5, 2, skin.lightened(0.15))
		box(img, 19, head_y + 8, 1, 1, ink)
	var end := Vector2i(27 - step, 41 + bob)
	if pose in ["reach", "use"]:
		end = Vector2i(37, 31 if pose == "reach" else 29)
	elif pose == "react":
		end = Vector2i(34, 26)
	line(img, Vector2i(26, 29 + bob), end, ink, 5)
	line(img, Vector2i(26, 29 + bob), end, light.darkened(0.19), 3)
	box(img, end.x - 1, end.y - 1, 4, 3, skin)
	return ImageTexture.create_from_image(img)

static func box(img: Image, x: int, y: int, w: int, h: int, color: Color) -> void:
	img.fill_rect(Rect2i(x, y, w, h).intersection(Rect2i(Vector2i.ZERO, img.get_size())), color)

static func line(img: Image, from: Vector2i, to: Vector2i, color: Color, thickness: int) -> void:
	var steps := maxi(absi(to.x - from.x), absi(to.y - from.y)) + 1
	for i in range(steps):
		var p := Vector2(from).lerp(Vector2(to), float(i) / max(steps - 1, 1)).round()
		box(img, int(p.x) - thickness / 2, int(p.y) - thickness / 2, thickness, thickness, color)
