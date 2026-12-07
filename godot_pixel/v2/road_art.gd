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


static func _shopfront(im: Image, x: int, y: int, width: int, height: int, seed: int) -> void:
	var brick := Color8(41, 52, 59) if seed % 3 else Color8(51, 54, 57)
	var trim := Color8(92, 99, 91) if seed % 2 else Color8(105, 85, 79)
	var sign := Color8(64, 121, 127) if seed % 2 else Color8(129, 74, 75)
	_rect(im, x, y, width, height, brick)
	_rect(im, x - 1, y - 2, width + 2, 3, Color8(25, 36, 46))
	_rect(im, x, y + 1, width, 2, trim)
	# Brick courses and offset mortar break up the wall without adding random noise.
	for yy in range(y + 4, y + height - 4, 6):
		_rect(im, x + 2, yy, width - 4, 1, Color8(48, 62, 68))
		for xx in range(x + 3 + (yy % 12) / 2, x + width - 2, 11):
			_rect(im, xx, yy - 4, 1, 4, Color8(52, 64, 68))
	# Sign boxes have deliberately different sizes, accents, and light falloff.
	var sign_y := y + maxi(5, height / 6)
	_rect(im, x + 2, sign_y - 1, width - 4, 8, Color8(15, 29, 40))
	_rect(im, x + 3, sign_y, width - 6, 5, sign)
	_rect(im, x + 3, sign_y, width - 6, 1, Color8(144, 177, 162) if seed % 2 else Color8(192, 129, 109))
	for block in range(maxi(2, width / 9)):
		_rect(im, x + 5 + block * 7, sign_y + 3, 3 + block % 2, 1, Color8(225, 191, 126))
	_rect(im, x + 3, sign_y + 7, width - 6, 2, trim)
	var glazing_y := sign_y + 10
	var glazing_h := maxi(5, y + height - glazing_y - 4)
	_rect(im, x + 4, glazing_y, width - 8, glazing_h, Color8(13, 25, 37))
	_rect(im, x + 6, glazing_y + 2, width - 12, glazing_h - 4, Color8(46, 75, 83))
	_rect(im, x + 7, glazing_y + 2, width - 14, 2, Color8(94, 129, 131))
	_rect(im, x + width / 2, glazing_y + 2, 2, glazing_h - 4, Color8(19, 35, 48))
	_rect(im, x + 8, glazing_y + glazing_h - 8, maxi(3, width / 6), 2, Color8(170, 136, 91))
	_rect(im, x + width - 14, glazing_y + glazing_h - 10, 4, 3, Color8(178, 145, 96))
	# A few authored interior silhouettes give each lit window a reason to exist.
	if seed % 3 == 2 and width > 35:
		_rect(im, x + 9, glazing_y + glazing_h - 15, 11, 3, Color8(111, 91, 70))
		_rect(im, x + 11, glazing_y + glazing_h - 20, 2, 5, Color8(169, 135, 89))
		_rect(im, x + 17, glazing_y + glazing_h - 19, 3, 4, Color8(83, 115, 110))
		_rect(im, x + width - 19, glazing_y + glazing_h - 22, 5, 12, Color8(23, 36, 44))
		_rect(im, x + width - 19, glazing_y + glazing_h - 23, 5, 2, Color8(163, 118, 82))
	elif seed % 3 == 0 and width > 30:
		_rect(im, x + 9, glazing_y + glazing_h - 15, 5, 10, Color8(26, 44, 50))
		_rect(im, x + 10, glazing_y + glazing_h - 16, 3, 2, Color8(206, 169, 109))
		_rect(im, x + width - 17, glazing_y + glazing_h - 12, 10, 2, Color8(124, 91, 70))
		_rect(im, x + width - 14, glazing_y + glazing_h - 17, 3, 5, Color8(165, 127, 89))
	_rect(im, x + 1, y + height - 4, width - 2, 2, trim)
	_rect(im, x + 2, y + height - 2, width - 4, 1, Color8(139, 115, 88))
	if seed % 2 == 0:
		# One storefront has a striped awning, another a flat brick parapet.
		_rect(im, x + 2, glazing_y - 2, width - 4, 3, Color8(128, 87, 76))
		for stripe in range(x + 3, x + width - 3, 7):
			_rect(im, stripe, glazing_y - 2, 3, 3, Color8(167, 149, 110))
	else:
		_rect(im, x + 2, glazing_y - 1, width - 4, 1, Color8(100, 120, 116))


static func _paint_depth_vehicle(im: Image, vanishing: int, horizon: int, depth: int, half_near: int, spec: Dictionary, t: float, moto: bool) -> void:
	# Width and height follow the same perspective power as the road edges.
	t = clampf(t, 0.08, 0.92)
	var yy := horizon + roundi(float(depth) * t)
	var cx := vanishing + roundi(float(spec.get("bend", 0)) * t * t)
	var span := maxi(4, roundi(float(half_near) * pow(t, 1.38) * (0.22 if moto else 0.34)))
	var body_h := maxi(4, span * (4 if moto else 3) / 5)
	var stroke := clampi(body_h / 11, 1, 3)
	if moto:
		var wheel := maxi(stroke, body_h / 6)
		var left := cx - span / 2
		var right := cx + span / 2
		_rect(im, left - wheel, yy - wheel * 2, wheel * 2, wheel * 2, Color8(12, 12, 14))
		_rect(im, right - wheel, yy - wheel * 2, wheel * 2, wheel * 2, Color8(12, 12, 14))
		var torso_w := maxi(stroke * 2, span * 3 / 5)
		_rect(im, cx - torso_w / 2, yy - body_h + body_h / 5, torso_w, body_h / 3, Color8(62, 70, 80))
		_rect(im, cx - torso_w / 3, yy - body_h, maxi(stroke * 2, torso_w * 2 / 3), body_h / 5, Color8(214, 218, 224))
		_rect(im, left, yy - wheel - stroke * 2, stroke + 1, stroke + 1, Color8(220, 36, 28))
	else:
		var top := yy - body_h
		_rect(im, cx - span / 2, top, span, body_h - maxi(2, body_h / 5), Color8(186, 142, 86))
		_rect(im, cx - span / 3, top + 1, span * 2 / 3, maxi(2, body_h / 4), Color8(64, 86, 102))
		_rect(im, cx - span / 2, yy - maxi(2, body_h / 5), maxi(2, span / 6), maxi(2, body_h / 5), Color8(16, 16, 18))
		_rect(im, cx + span / 2 - maxi(2, span / 6), yy - maxi(2, body_h / 5), maxi(2, span / 6), maxi(2, body_h / 5), Color8(16, 16, 18))
		if span >= 8:
			_rect(im, cx - 2, top + body_h / 3, 4, 4, Color8(48, 48, 52))


static func paint(im: Image, spec: Dictionary, frame_index: int) -> void:
	var w := im.get_width()
	var h := im.get_height()
	var horizon := int(spec.get("horizon", 140))
	var portrait := str(spec.get("aspect", "landscape")) == "portrait"
	if portrait:
		horizon = 104
	var vertical_shift := horizon - 140
	var yaw := roundi(float(spec.get("yaw_amplitude", 0.0)) * sin(float(frame_index) * float(spec.get("yaw_rate", 0.04))))
	# Looking right moves the outside world to the left of the viewer.
	var vanishing := int(spec.get("vanishing_x", w / 2)) - yaw
	var half_near := int(spec.get("half_near", 140))
	var speed := int(spec.get("speed", 3))

	# Four discrete sky tones and a thin mist band, kept crisp in the native palette.
	_rect(im, 0, 0, w, horizon - 76, Color8(15, 24, 40))
	_rect(im, 0, horizon - 76, w, 38, Color8(23, 36, 52))
	_rect(im, 0, horizon - 38, w, 24, Color8(29, 47, 61))
	_rect(im, 0, horizon - 14, w, 14, Color8(44, 62, 69))
	for cloud in range(10):
		var cx := (_hash(cloud, 5) + cloud * 53) % (w + 80) - 40
		var cy := maxi(3, 18 + vertical_shift / 2 + _hash(cloud, 8) % 69)
		_rect(im, cx, cy, 26 + cloud % 5 * 8, 2, Color8(34, 49, 63))
		_rect(im, cx + 9, cy + 2, 34, 2, Color8(31, 47, 61))
	# Two staggered skyline planes frame the vanishing point.
	for side in range(2):
		for n in range(5):
			var width := 20 + n * 7
			var bx := n * 28 - 35 - yaw / 7 if side == 0 else w - n * 28 - yaw / 7
			_building(im, bx, 68 + vertical_shift + n * 7 + _hash(n, side) % 17, width, horizon + 12, n + side * 11, true)
	for side in range(2):
		for n in range(3):
			var bx := n * 34 - 52 - yaw / 4 if side == 0 else w - n * 34 - yaw / 4
			_building(im, bx, 84 + vertical_shift + n * 9 + _hash(n, side + 17) % 8, 45, horizon + 26, n + side * 23, false)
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
		# Lane paint and curb chips appear only once the row is close enough to carry them.
		if t > 0.20 and y > horizon + 13 and ((y + frame_index * speed / 4) % 17 < 12):
			_rect(im, left, y, maxi(1, roundi(t * 2)), 1, Color8(151, 142, 100))
			_rect(im, right - maxi(1, roundi(t * 2)), y, maxi(1, roundi(t * 2)), 1, Color8(157, 147, 105))
		# Dashes stay, but the horizon row is a single tone so distant texture does not outrank the mountains.
		if t > 0.10:
			var dash_phase := (roundi(t * t * 175.0) + frame_index * speed) % 32
			if dash_phase < 16:
				_rect(im, center - maxi(1, roundi(t * 2.0)), y, maxi(1, roundi(t * 3.0)), 1, Color8(235, 224, 166))
		if t > 0.42 and y > horizon + 20 and y % 4 == 0:
			for n in range(3):
				var rx := left + 5 + _hash(y / 4, n) % maxi(1, spread * 2 - 11)
				if _hash(n + frame_index / 3, y) % 5 < 2:
					_rect(im, rx, y, 2 + roundi(t * 3.0), 1, Color8(70, 92, 104) if n % 2 else Color8(101, 91, 74))
		if t > 0.55 and y > horizon + 32 and y % 9 == 0:
			_rect(im, left - 26, y, maxi(1, roundi(t * 10.0)), 1, Color8(95, 89, 73))
			_rect(im, right + 15, y, maxi(1, roundi(t * 8.0)), 1, Color8(95, 89, 73))
		if t > 0.68 and y > horizon + 45 and y % 21 == 0:
			_rect(im, left + 15, y, maxi(3, roundi(t * 28.0)), 2, Color8(56, 83, 96))
			_rect(im, right - 28, y, maxi(3, roundi(t * 24.0)), 1, Color8(96, 84, 71))

	# Pools are clusters of stepped ink and deliberate amber reflections.
	for pool in range(4):
		var py := horizon + 42 + pool * 15
		var pt := float(py - horizon) / float(depth)
		var px: int = vanishing + int([-24, 19, -38, 32][pool])
		for dy in range(8 + pool * 2):
			var band := maxi(2, 11 + pool * 4 - absi(dy - 4 - pool) * 2)
			_rect(im, px - band / 2, py + dy, band, 1, Color8(43, 65, 78) if dy % 2 else Color8(48, 71, 82))
			if dy % 3 == 0:
				_rect(im, px - 2 + dy % 5, py + dy, maxi(2, roundi(4.0 * pt)), 1, Color8(157, 130, 91))
	# Bespoke depths and silhouettes rather than six same-size repeated facades.
	_shopfront(im, -15 - yaw / 4, 106 + vertical_shift, 62, 90, 2)
	_shopfront(im, 51 - yaw / 3, 123 + vertical_shift, 43, 64, 3)
	_shopfront(im, 101 - yaw / 2, 137 + vertical_shift, 25, 40, 4)
	_shopfront(im, w - 47 - yaw / 4, 109 + vertical_shift, 65, 89, 5)
	_shopfront(im, w - 93 - yaw / 3, 126 + vertical_shift, 39, 61, 6)
	_shopfront(im, w - 130 - yaw / 2, 139 + vertical_shift, 24, 38, 7)

	# Perspective depth cues: repeated lamps and roadside bollards grow toward camera.
	for index in range(2):
		var t: float = float([0.29, 0.61][index])
		var yy := horizon + roundi(float(depth) * t)
		var cx := vanishing + roundi(float(spec.get("bend", 0)) * t * t)
		var edge := roundi(float(half_near) * pow(t, 1.38)) + 8
		_lamp(im, cx - edge - 12, yy, index + 2)
		if index == 1:
			_lamp(im, cx + edge + 8, yy, index + 2)
		for side in [-1, 1]:
			var post_x: int = cx + side * (edge + 2)
			_rect(im, post_x, yy - 5 - index * 3, 2 + index, 6 + index * 3, Color8(194, 181, 129))
			_rect(im, post_x, yy - 2, 2 + index, 2, Color8(92, 109, 112))
	# Near posts are tall and bolted. Far posts are a short tick. A gantry sits in the middle distance.
	for rail_i in range(4):
		var rt: float = float([0.24, 0.40, 0.58, 0.80][rail_i])
		var rail_ground := horizon + roundi(float(depth) * rt)
		var rail_cx := vanishing + roundi(float(spec.get("bend", 0)) * rt * rt)
		var rail_edge := roundi(float(half_near) * pow(rt, 1.38))
		var post_h := 3 + rail_i * 4
		var post_w := 1 + rail_i / 2
		for side in [-1, 1]:
			var post_x: int = rail_cx + side * (rail_edge + 4)
			_rect(im, post_x, rail_ground - post_h, post_w, post_h, Color8(150, 156, 150))
			if rail_i >= 2:
				_rect(im, post_x - 1, rail_ground - post_h + 2, post_w + 2, 1, Color8(90, 96, 98))
			if rail_i == 3:
				_rect(im, post_x + side * 2, rail_ground - 2, 3, 2, Color8(70, 74, 72))
		if rail_i >= 1:
			var rail_band := rail_ground - maxi(2, post_h / 3)
			_rect(im, rail_cx - rail_edge - 4, rail_band, rail_edge * 2 + 8, 1, Color8(120, 126, 122))
	var gantry_t := 0.36
	var gantry_y := horizon + roundi(float(depth) * gantry_t)
	var gantry_c := vanishing + roundi(float(spec.get("bend", 0)) * gantry_t * gantry_t)
	var gantry_half := roundi(float(half_near) * pow(gantry_t, 1.38)) + 18
	var gantry_h := 8
	_rect(im, gantry_c - gantry_half, gantry_y - gantry_h - 10, 3, gantry_h + 10, Color8(92, 78, 64))
	_rect(im, gantry_c + gantry_half - 3, gantry_y - gantry_h - 10, 3, gantry_h + 10, Color8(92, 78, 64))
	_rect(im, gantry_c - gantry_half, gantry_y - gantry_h - 10, gantry_half * 2, 3, Color8(168, 132, 78))
	_rect(im, gantry_c - 8, gantry_y - gantry_h - 7, 16, 5, Color8(24, 26, 28))
	# Optional chase. Depth is 0 at the horizon and 1 at the bottom of the frame.
	# A second, smaller depth is the vehicle ahead, so the gap reads without subtitles.
	var chase_depth := float(spec.get("chase_depth", -1.0))
	if chase_depth > 0.05:
		var lead_depth := float(spec.get("chase_lead_depth", chase_depth * 0.62))
		_paint_depth_vehicle(im, vanishing, horizon, depth, half_near, spec, lead_depth, false)
		_paint_depth_vehicle(im, vanishing, horizon, depth, half_near, spec, chase_depth, true)
	# Pixel rain is parallax shifted while static architecture remains sharp.
	for n in range(80):
		var xx := (_hash(n, 97) + frame_index * (1 + n % 3)) % (w + 30) - 15
		var yy := (_hash(n, 29) + frame_index * (3 + n % 4)) % h
		_line(im, xx, yy, xx - 2 - n % 3, yy + 4 + n % 3, Color8(84, 112, 130) if n % 4 else Color8(134, 160, 166))
