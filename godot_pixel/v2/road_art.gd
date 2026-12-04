extends RefCounted
## Hand placed, palette limited rain street for the driver's point of view.
## Painted at the scene's native 320 px resolution before nearest neighbour export.

static func _rect(im: Image, x: int, y: int, width: int, height: int, ink: Color) -> void:
	var box := Rect2i(x, y, width, height).intersection(Rect2i(0, 0, im.get_width(), im.get_height()))
	if box.has_area():
		im.fill_rect(box, ink)


static func _line(im: Image, x0: int, y0: int, x1: int, y1: int, ink: Color, thickness: int = 1) -> void:
	var steps := maxi(absi(x1 - x0), absi(y1 - y0))
	for step in range(steps + 1):
		var t := float(step) / float(maxi(steps, 1))
		_rect(im, roundi(lerpf(float(x0), float(x1), t)), roundi(lerpf(float(y0), float(y1), t)), thickness, thickness, ink)


static func _hash(x: int, y: int) -> int:
	return absi((x * 1277 + y * 4253 + x * y * 83 + 6247) % 7919)


static func _building(im: Image, x: int, roof: int, width: int, bottom: int, seed: int, distant: bool) -> void:
	var face := Color8(20, 34, 48) if distant else Color8(25, 39, 52)
	var shade := Color8(15, 28, 42) if distant else Color8(15, 27, 38)
	_rect(im, x, roof, width, bottom - roof, face)
	_rect(im, x, roof, width, 2, Color8(54, 68, 75))
	_rect(im, x + 2, roof + 3, 2, bottom - roof - 3, Color8(40, 55, 65))
	_rect(im, x + width - 5, roof + 3, 5, bottom - roof - 3, shade)
	for row in range(roof + 8, bottom - 4, 11 if distant else 14):
		for col in range(x + 8, x + width - 6, 11 if distant else 13):
			var lit := _hash(col + seed, row) % 5 < 2
			_rect(im, col - 1, row - 1, 7, 8, Color8(10, 20, 35))
			_rect(im, col, row, 5, 6, Color8(149, 128, 86) if lit else Color8(48, 74, 83))
			if lit:
				_rect(im, col, row, 5, 1, Color8(215, 171, 105))
				_rect(im, col + 2, row, 1, 6, Color8(72, 67, 66))
			else:
				_rect(im, col, row + 3, 5, 1, Color8(34, 56, 69))


static func _lamp(im: Image, x: int, y: int, scale: int) -> void:
	var height := 20 + scale * 13
	_rect(im, x, y - height, 2 + scale / 2, height, Color8(45, 57, 66))
	_rect(im, x - 1, y - height, 2, height, Color8(99, 105, 98))
	_rect(im, x - 1, y - height - 3, 10 + scale * 2, 2, Color8(112, 116, 106))
	_rect(im, x + 6 + scale * 2, y - height - 4, 4 + scale, 4, Color8(252, 216, 139))
	_rect(im, x + 5 + scale * 2, y - height - 5, 6 + scale, 1, Color8(255, 225, 170))
	for glow in range(3):
		_rect(im, x + 7 + scale * 2 - glow * 2, y - height + glow * 2, 4 + glow * 4, 1, Color8(106, 105, 86))


static func _shopfront(im: Image, x: int, y: int, right_side: bool, seed: int) -> void:
	# Small repeated street facades recede into the junction, rather than a flat verge.
	var facade := Color8(41, 52, 59)
	_rect(im, x, y, 34, 39, facade)
	_rect(im, x, y, 34, 3, Color8(91, 95, 83))
	_rect(im, x + 3, y + 6, 26, 8, Color8(24, 43, 52))
	_rect(im, x + 4, y + 7, 24, 5, Color8(96, 137, 138) if seed % 2 else Color8(138, 100, 82))
	for block in range(4):
		_rect(im, x + 5 + block * 5, y + 10, 3, 1, Color8(215, 188, 122))
	_rect(im, x + 4, y + 17, 25, 17, Color8(13, 25, 37))
	_rect(im, x + 6, y + 18, 21, 14, Color8(54, 83, 91))
	_rect(im, x + 7, y + 18, 18, 2, Color8(102, 130, 132))
	_rect(im, x + 16, y + 19, 2, 14, Color8(19, 35, 48))
	_rect(im, x + 9, y + 27, 6, 2, Color8(168, 136, 90))
	_rect(im, x + 20, y + 26, 4, 3, Color8(164, 135, 89))
	_rect(im, x + 2, y + 35, 30, 2, Color8(92, 95, 82))
	if right_side:
		_rect(im, x, y + 3, 3, 32, Color8(15, 27, 40))
	else:
		_rect(im, x + 31, y + 3, 3, 32, Color8(15, 27, 40))


static func paint(im: Image, spec: Dictionary, frame_index: int) -> void:
	var w := im.get_width()
	var h := im.get_height()
	var horizon := int(spec.get("horizon", 140))
	var yaw := roundi(float(spec.get("yaw_amplitude", 0.0)) * sin(float(frame_index) * float(spec.get("yaw_rate", 0.04))))
	# Looking right moves the outside world to the left of the viewer.
	var vanishing := int(spec.get("vanishing_x", w / 2)) - yaw
	var half_near := int(spec.get("half_near", 140))
	var speed := int(spec.get("speed", 3))

	# Four discrete sky tones and a thin mist band, kept crisp in the native palette.
	_rect(im, 0, 0, w, 52, Color8(15, 24, 40))
	_rect(im, 0, 52, w, 38, Color8(23, 36, 52))
	_rect(im, 0, 90, w, 36, Color8(29, 47, 61))
	_rect(im, 0, 126, w, horizon - 126, Color8(44, 62, 69))
	for cloud in range(10):
		var cx := (_hash(cloud, 5) + cloud * 53) % (w + 80) - 40
		var cy := 18 + _hash(cloud, 8) % 69
		_rect(im, cx, cy, 26 + cloud % 5 * 8, 2, Color8(34, 49, 63))
		_rect(im, cx + 9, cy + 2, 34, 2, Color8(31, 47, 61))
	# Two staggered skyline planes frame the vanishing point.
	for side in range(2):
		for n in range(5):
			var width := 20 + n * 7
			var bx := n * 28 - 35 - yaw / 7 if side == 0 else w - n * 28 - yaw / 7
			_building(im, bx, 68 + n * 7 + _hash(n, side) % 17, width, horizon + 12, n + side * 11, true)
	for side in range(2):
		for n in range(3):
			var bx := n * 34 - 52 - yaw / 4 if side == 0 else w - n * 34 - yaw / 4
			_building(im, bx, 84 + n * 9 + _hash(n, side + 17) % 8, 45, horizon + 26, n + side * 23, false)
	var depth := maxi(1, h - horizon)
	for y in range(horizon, h):
		var t := float(y - horizon) / float(depth)
		var spread := maxi(1, roundi(float(half_near) * pow(t, 1.38)))
		var center := vanishing + roundi(float(spec.get("bend", 0)) * t * t)
		var left := center - spread
		var right := center + spread
		var stripe := ((y + frame_index * speed) / 3) % 11
		_rect(im, 0, y, w, 1, Color8(30, 47, 51) if stripe < 6 else Color8(34, 51, 54))
		_rect(im, left - 9, y, 9, 1, Color8(48, 61, 65))
		_rect(im, right + 1, y, 9, 1, Color8(48, 61, 65))
		if y % 7 == 0:
			_rect(im, left - 9, y, 9, 1, Color8(83, 88, 79))
			_rect(im, right + 1, y, 9, 1, Color8(83, 88, 79))
		_rect(im, left, y, spread * 2 + 1, 1, Color8(32, 44, 57) if stripe < 6 else Color8(36, 49, 61))
		if y > horizon + 13 and ((y + frame_index * speed / 4) % 17 < 12):
			_rect(im, left, y, maxi(1, roundi(t * 2)), 1, Color8(151, 142, 100))
			_rect(im, right - maxi(1, roundi(t * 2)), y, maxi(1, roundi(t * 2)), 1, Color8(157, 147, 105))
		# Animated dashed median lines lengthen with perspective.
		var dash_phase := (roundi(t * t * 175.0) + frame_index * speed) % 32
		if dash_phase < 16:
			_rect(im, center - maxi(1, roundi(t * 2.0)), y, maxi(1, roundi(t * 3.0)), 1, Color8(235, 224, 166))
		# Narrow, broken reflections; a solid bright stripe reads like a flat vector road.
		if y > horizon + 20:
			for n in range(7):
				var rx := left + 5 + _hash(y / 4, n) % maxi(1, spread * 2 - 11)
				if _hash(n + frame_index / 3, y) % 9 < 2:
					_rect(im, rx, y, 1 + roundi(t * 3.0), 1, Color8(75, 91, 99) if n % 2 else Color8(105, 97, 82))
		if y > horizon + 32 and y % 9 == 0:
			_rect(im, left - 26, y, maxi(1, roundi(t * 10.0)), 1, Color8(95, 89, 73))
			_rect(im, right + 15, y, maxi(1, roundi(t * 8.0)), 1, Color8(95, 89, 73))
		if y > horizon + 45 and y % 21 == 0:
			_rect(im, left + 15, y, maxi(3, roundi(t * 28.0)), 2, Color8(56, 83, 96))
			_rect(im, right - 28, y, maxi(3, roundi(t * 24.0)), 1, Color8(96, 84, 71))

	# Streetfronts in the foreground are clipped naturally by the later cabin trim.
	for side in range(2):
		for n in range(3):
			var street_x := 28 + n * 28 - yaw / 3 if side == 0 else w - 59 - n * 28 - yaw / 3
			_shopfront(im, street_x, 133 + n * 8, side == 1, n + side)

	# Perspective depth cues: repeated lamps and roadside bollards grow toward camera.
	for index in range(3):
		var t: float = float([0.16, 0.35, 0.63][index])
		var yy := horizon + roundi(float(depth) * t)
		var cx := vanishing + roundi(float(spec.get("bend", 0)) * t * t)
		var edge := roundi(float(half_near) * pow(t, 1.38)) + 8
		_lamp(im, cx - edge - 12, yy, index + 1)
		_lamp(im, cx + edge + 8, yy, index + 1)
		for side in [-1, 1]:
			var post_x: int = cx + side * (edge + 2)
			_rect(im, post_x, yy - 5 - index * 3, 2 + index, 6 + index * 3, Color8(194, 181, 129))
			_rect(im, post_x, yy - 2, 2 + index, 2, Color8(92, 109, 112))
	# Pixel rain is parallax shifted while static architecture remains sharp.
	for n in range(80):
		var xx := (_hash(n, 97) + frame_index * (1 + n % 3)) % (w + 30) - 15
		var yy := (_hash(n, 29) + frame_index * (3 + n % 4)) % h
		_line(im, xx, yy, xx - 2 - n % 3, yy + 4 + n % 3, Color8(84, 112, 130) if n % 4 else Color8(134, 160, 166))
