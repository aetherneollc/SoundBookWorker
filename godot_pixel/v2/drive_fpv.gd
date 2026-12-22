extends RefCounted
## Pinhole highway renderer (320x180 landscape viewport, portrait-safe).
## Right-hand traffic only: vehicle centers sit at +5.25m (outer) and +1.75m (inner).
## Double yellow is x=0. Cockpit chrome comes from the photo vehicle_pack.

const LANE_W := 3.5
const ROAD_HALF_M := 7.0
const LANE_OUTER_M := 5.25
const LANE_INNER_M := 1.75
const YELLOW_X_M := 0.12
const YELLOW_W_M := 0.12
const EDGE_W_M := 0.18
const CURB_W_M := 0.45
const SHOULDER_PAVED_M := 2.4
const DASH_X_M := LANE_W
const DASH_W_M := 0.15
const DASH_PERIOD_M := 12.0
const DASH_LEN_M := 3.0
const POLE_X_M := 10.2
const POLE_EVERY_M := 24.0
const GUARD_EVERY_M := 4.0
const BIKE_FOLLOW_M := 2.75
const HEAD_YAW_LIMIT := 28.0
const HEAD_PITCH_LIMIT := 6.0
const PARALLAX_FAR := 0.62
const PARALLAX_ROAD := 0.36
const PARALLAX_CABIN := 10.0
const PARALLAX_COLUMN := 7.0
const ROUTE_CYCLE_M := 640.0
const MILE_GANTRY_M := 120.0
const MILE_OVERPASS_M := 260.0
const MILE_TUNNEL_M := 420.0

# spec.lane_change = false: the vehicle keeps its lane, with no overtaking and no indicator.
# Set once per paint() call; the lane helpers below are static and take only a frame number.
static var _keeps_lane := false


static func _rect(im: Image, x: int, y: int, w: int, h: int, color: Color) -> void:
	var box := Rect2i(x, y, w, h).intersection(Rect2i(0, 0, im.get_width(), im.get_height()))
	if box.has_area():
		im.fill_rect(box, color)


static func _plot(im: Image, x: int, y: int, color: Color) -> void:
	if x < 0 or y < 0 or x >= im.get_width() or y >= im.get_height():
		return
	im.set_pixel(x, y, color)


static func _line(im: Image, x0: int, y0: int, x1: int, y1: int, color: Color) -> void:
	var steps := maxi(absi(x1 - x0), absi(y1 - y0))
	for i in range(steps + 1):
		var t := float(i) / float(maxi(1, steps))
		_plot(im, roundi(lerpf(float(x0), float(x1), t)), roundi(lerpf(float(y0), float(y1), t)), color)


static func _line_above(im: Image, x0: int, y0: int, x1: int, y1: int, color: Color, clip_y: int) -> void:
	var steps := maxi(absi(x1 - x0), absi(y1 - y0))
	for i in range(steps + 1):
		var t := float(i) / float(maxi(1, steps))
		var y := roundi(lerpf(float(y0), float(y1), t))
		if y < clip_y:
			_plot(im, roundi(lerpf(float(x0), float(x1), t)), y, color)


static func _thick_line_above(im: Image, x0: int, y0: int, x1: int, y1: int, radius: int, color: Color, clip_y: int) -> void:
	var steps := maxi(absi(x1 - x0), absi(y1 - y0))
	for i in range(steps + 1):
		var t := float(i) / float(maxi(1, steps))
		var px := roundi(lerpf(float(x0), float(x1), t))
		var py := roundi(lerpf(float(y0), float(y1), t))
		for oy in range(-radius, radius + 1):
			var y := py + oy
			if y >= clip_y:
				continue
			for ox in range(-radius, radius + 1):
				_plot(im, px + ox, y, color)


static func _circle_outline(im: Image, cx: int, cy: int, rx: float, ry: float, thickness: float, color: Color) -> void:
	var x0 := int(cx - rx - 2)
	var x1 := int(cx + rx + 2)
	var y0 := int(cy - ry - 2)
	var y1 := int(cy + ry + 2)
	for y in range(y0, y1 + 1):
		for x in range(x0, x1 + 1):
			var d := pow(float(x - cx) / rx, 2.0) + pow(float(y - cy) / ry, 2.0)
			if d >= 1.0 - thickness and d <= 1.0 + thickness:
				_plot(im, x, y, color)


static func _digits(im: Image, text: String, x: int, y: int, color: Color, scale: int = 1) -> void:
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
	var step := maxi(1, scale)
	for i in range(text.length()):
		var ch := text.substr(i, 1)
		if not glyphs.has(ch):
			continue
		var rows: Array = glyphs[ch]
		for yy in range(5):
			var row := str(rows[yy])
			for xx in range(3):
				if row.substr(xx, 1) == "1":
					_rect(im, x + (i * 4 + xx) * step, y + yy * step, step, step, color)


static func _smoothstep(t: float) -> float:
	var x := clampf(t, 0.0, 1.0)
	return x * x * (3.0 - 2.0 * x)


static func _lane_state(frame_index: int) -> Dictionary:
	# 180-frame overtake. veh_x_m stays in [+1.75, +5.25], never within 1.2m of x=0.
	var cyc := fposmod(float(frame_index), 180.0)
	var lane_x := LANE_OUTER_M
	var lane_steer := 0.0
	var signal_dir := 0
	if _keeps_lane:
		return {"lane_x": lane_x, "veh_x_m": lane_x, "signal": 0, "steer": 0.0, "cyc": cyc}
	if cyc >= 32.0 and cyc < 68.0:
		signal_dir = -1
	elif cyc >= 116.0 and cyc < 148.0:
		signal_dir = 1
	var u := 0.0
	if cyc >= 44.0 and cyc < 68.0:
		u = (cyc - 44.0) / 24.0
		lane_x = lerpf(LANE_OUTER_M, LANE_INNER_M, _smoothstep(u))
		lane_steer = -0.65 * sin(u * PI)
	elif cyc >= 68.0 and cyc < 124.0:
		lane_x = LANE_INNER_M
	elif cyc >= 124.0 and cyc < 148.0:
		u = (cyc - 124.0) / 24.0
		lane_x = lerpf(LANE_INNER_M, LANE_OUTER_M, _smoothstep(u))
		lane_steer = 0.65 * sin(u * PI)
	return {
		"lane_x": lane_x,
		"veh_x_m": lane_x,
		"signal": signal_dir,
		"steer": lane_steer,
		"cyc": cyc,
	}


static func _lead_distance(cyc: float) -> float:
	# Closes at 0.5 m/frame (12 m/s). Checkpoints:
	# frame 44 -> 34m (>=22, still same lane), 68 -> 22m, 104 -> 4m (adjacent),
	# 124 -> -6m (behind the camera before the merge), next car = this + 90m (>=55).
	return 22.0 - 0.5 * (cyc - 68.0)


static func _curve_offset_m(k: float, d: float) -> float:
	return 0.5 * k * d * d


static func _screen_x(vp_x: float, world_x: float, cam_x_m: float, k: float, d: float, focal_px: float) -> float:
	var dist := maxf(d, 0.05)
	var px_per_m := focal_px / dist
	return vp_x + (world_x - cam_x_m - _curve_offset_m(k, dist)) * px_per_m


static func _y_of_d(horizon: int, focal_px: float, cam_h: float, d: float) -> int:
	return horizon + roundi(focal_px * cam_h / maxf(d, 0.05))


static func _frame_from_deg(deg: float, n_frames: int, deadzone: float) -> int:
	var n := maxi(1, n_frames)
	if n <= 1:
		return 0
	if absf(deg) < deadzone:
		return clampi(n / 2, 0, n - 1)
	var idx := roundi((clampf(deg, -10.0, 10.0) + 10.0) / 20.0 * float(n - 1))
	return clampi(idx, 0, n - 1)


static func _blend_clipped(dst: Image, src: Image, src_rect: Rect2i, dest: Vector2i) -> void:
	if src == null or dst == null:
		return
	var sx := src_rect.position.x
	var sy := src_rect.position.y
	var w := src_rect.size.x
	var h := src_rect.size.y
	var x0 := dest.x
	var y0 := dest.y
	if sx < 0:
		w += sx
		x0 -= sx
		sx = 0
	if sy < 0:
		h += sy
		y0 -= sy
		sy = 0
	if w < 1 or h < 1:
		return
	if sx >= src.get_width() or sy >= src.get_height():
		return
	w = mini(w, src.get_width() - sx)
	h = mini(h, src.get_height() - sy)
	if x0 < 0:
		sx -= x0
		w += x0
		x0 = 0
	if y0 < 0:
		sy -= y0
		h += y0
		y0 = 0
	if w < 1 or h < 1 or sx < 0 or sy < 0:
		return
	if sx >= src.get_width() or sy >= src.get_height():
		return
	w = mini(w, src.get_width() - sx)
	h = mini(h, src.get_height() - sy)
	if x0 >= dst.get_width() or y0 >= dst.get_height():
		return
	w = mini(w, dst.get_width() - x0)
	h = mini(h, dst.get_height() - y0)
	if w < 1 or h < 1:
		return
	var use := src
	if src.get_format() != Image.FORMAT_RGBA8:
		use = src.duplicate()
		use.convert(Image.FORMAT_RGBA8)
	dst.blend_rect(use, Rect2i(sx, sy, w, h), Vector2i(x0, y0))


static func _world_span(im: Image, y: int, vp_x: float, cam_x_m: float, k: float, d: float, focal_px: float, x0_m: float, x1_m: float, vx: int, vw: int, color: Color) -> void:
	var a := _screen_x(vp_x, x0_m, cam_x_m, k, d, focal_px)
	var b := _screen_x(vp_x, x1_m, cam_x_m, k, d, focal_px)
	var left := roundi(minf(a, b))
	var right := roundi(maxf(a, b))
	if right <= left:
		right = left + 1
	var x_start := maxi(left, vx)
	var x_end := mini(right, vx + vw)
	if x_end > x_start:
		_rect(im, x_start, y, x_end - x_start, 1, color)


static func _draw_roadside_lod(im: Image, cx: int, ground_y: int, side: int, lod: int, seg_idx: int, desert: bool) -> void:
	var arm_dir := -side
	_rect(im, cx - 2 - lod, ground_y, 5 + lod * 2, 1, Color8(26, 20, 18, 255) if desert else Color8(18, 22, 30, 255))
	if desert:
		var wood := Color8(92, 64, 44, 255)
		var wood_hi := Color8(138, 102, 70, 255)
		var sign_y := Color8(236, 190, 62, 255)
		var billboard := sign_y
		var shrub := Color8(88, 98, 54, 255)
		match lod:
			0:
				_rect(im, cx, ground_y - 9, 1, 9, wood)
				_rect(im, cx - 2, ground_y - 8, 5, 1, wood_hi)
			1:
				_rect(im, cx, ground_y - 18, 2, 18, wood)
				_rect(im, cx - 4, ground_y - 16, 10, 1, wood_hi)
				if seg_idx % 2 == 0:
					_rect(im, cx + side * 4, ground_y - 3, 4, 3, shrub)
			2:
				_rect(im, cx - 1, ground_y - 30, 2, 30, wood)
				_rect(im, cx - 6, ground_y - 26, 13, 2, wood_hi)
				if seg_idx % 4 == 0:
					_rect(im, cx + side * 4, ground_y - 18, 9, 9, Color8(24, 20, 18, 255))
					_rect(im, cx + side * 5, ground_y - 17, 7, 7, billboard)
			_:
				_rect(im, cx - 1, ground_y - 46, 3, 46, wood)
				_rect(im, cx - 9, ground_y - 40, 18, 2, wood_hi)
				if seg_idx % 4 == 0:
					_rect(im, cx + side * 6, ground_y - 26, 12, 12, Color8(24, 20, 18, 255))
					_rect(im, cx + side * 7, ground_y - 25, 10, 10, billboard)
		if seg_idx % 3 == 1 and lod >= 1:
			var cactus := Color8(48, 104, 52, 255)
			var arm := Color8(72, 132, 64, 255)
			var ch := 8 + lod * 4
			var bx := cx + side * (6 + lod)
			_rect(im, bx, ground_y - ch, 2, ch, cactus)
			_rect(im, bx - 3, ground_y - ch + 3, 3, 2, arm)
			_rect(im, bx + 2, ground_y - ch + 5, 3, 2, arm)
		elif seg_idx % 3 == 2 and lod >= 1:
			var rx := cx + side * (5 + lod)
			_rect(im, rx, ground_y - 3, 5 + lod, 3, Color8(132, 104, 78, 255))
			_rect(im, rx + 1, ground_y - 5, 3, 2, Color8(156, 128, 96, 255))
		return
	var pole_c := Color8(58, 70, 86, 255)
	var pole_hi := Color8(128, 148, 162, 255)
	var lamp_c := Color8(255, 224, 132, 255) if (seg_idx % 4 != 0) else Color8(110, 224, 240, 255)
	var sign_c := Color8(224, 72, 72, 255) if seg_idx % 2 == 0 else Color8(60, 178, 172, 255)
	match lod:
		0:
			_rect(im, cx, ground_y - 10, 1, 10, pole_c)
			_plot(im, cx + arm_dir, ground_y - 10, lamp_c)
		1:
			_rect(im, cx, ground_y - 20, 2, 20, pole_c)
			_rect(im, mini(cx, cx + arm_dir * 5), ground_y - 20, 6, 1, pole_hi)
			_rect(im, cx + arm_dir * 4, ground_y - 19, 2, 2, lamp_c)
		2:
			_rect(im, cx - 1, ground_y - 34, 3, 34, pole_c)
			_rect(im, cx, ground_y - 34, 1, 34, pole_hi)
			_rect(im, mini(cx, cx + arm_dir * 10), ground_y - 35, 11, 2, pole_hi)
			_rect(im, cx + arm_dir * 9, ground_y - 33, 4, 3, lamp_c)
			if seg_idx % 4 == 0:
				_rect(im, cx + side * 4, ground_y - 20, 10, 7, Color8(20, 24, 34, 255))
				_rect(im, cx + side * 5, ground_y - 19, 8, 5, sign_c)
		_:
			_rect(im, cx - 2, ground_y - 52, 4, 52, pole_c)
			_rect(im, cx - 1, ground_y - 52, 1, 52, pole_hi)
			_rect(im, mini(cx, cx + arm_dir * 15), ground_y - 53, 16, 3, pole_hi)
			_rect(im, cx + arm_dir * 14, ground_y - 50, 6, 4, lamp_c)
			_rect(im, cx + arm_dir * 13, ground_y - 46, 4, 2, Color8(255, 246, 204, 255))
			if seg_idx % 4 == 0:
				_rect(im, cx + side * 5, ground_y - 28, 16, 11, Color8(20, 24, 34, 255))
				_rect(im, cx + side * 6, ground_y - 27, 14, 9, sign_c)


static func _pack_image(pack: Dictionary, key: String) -> Image:
	var img = pack.get(key, null)
	if img is Image:
		return img
	return null


static func _draw_traffic_car(im: Image, cx: int, cy: int, tw: int, th: int, spr: Image, oncoming: bool, road_bottom: int) -> void:
	if tw < 1 or th < 1 or cy < -8:
		return
	var shadow_w := maxi(3, tw / 2)
	_rect(im, cx - shadow_w - 1, cy, shadow_w * 2 + 2, 2, Color8(18, 20, 26, 255))
	_rect(im, cx - maxi(1, shadow_w / 2), cy, maxi(2, shadow_w), 1, Color8(6, 7, 10, 255))
	if spr != null and not spr.is_empty() and spr.get_width() > 0 and spr.get_height() > 0:
		var scaled := spr.duplicate()
		scaled.resize(tw, th, Image.INTERPOLATE_NEAREST)
		var dest_y := cy - th
		var src_y := 0
		var draw_h := th
		if cy > road_bottom:
			draw_h = th - (cy - road_bottom)
		if dest_y < 0:
			var cut := -dest_y
			src_y += cut
			draw_h -= cut
			dest_y = 0
		if draw_h >= 1:
			_blend_clipped(im, scaled, Rect2i(0, src_y, tw, draw_h), Vector2i(cx - tw / 2, dest_y))
		return
	var top := cy - th
	var bot := mini(cy, road_bottom)
	if bot - top < 2:
		return
	var body := Color8(232, 236, 240, 255) if oncoming else Color8(176, 64, 58, 255)
	var glass := Color8(36, 52, 74, 255)
	var light := Color8(255, 246, 200, 255) if oncoming else Color8(255, 72, 64, 255)
	_rect(im, cx - tw / 2, top, tw, bot - top, body)
	var cab_h := mini(maxi(2, th / 3), bot - top)
	_rect(im, cx - tw / 4, top, maxi(2, tw / 2), cab_h, glass)
	if tw >= 8 and bot - top > 4:
		var ly := top + maxi(2, (bot - top) / 2)
		_rect(im, cx - tw / 2 + 1, ly, maxi(1, tw / 8), 2, light)
		_rect(im, cx + tw / 2 - maxi(2, tw / 8) - 1, ly, maxi(1, tw / 8), 2, light)


static func _hashi(n: int) -> int:
	return posmod(n * 1103515245 + 12345, 65536)


static func _draw_peak(im: Image, cx: int, ground_y: int, half_w: int, height: int, body: Color, cap: Color) -> void:
	if height < 2 or half_w < 1:
		return
	for row in range(height):
		var width_f := float(half_w) * (0.18 + 0.82 * float(row) / float(maxi(1, height)))
		var hw := maxi(1, roundi(width_f))
		var y := ground_y - height + row
		var col := cap if (height - row) <= maxi(2, height / 5) else body
		_rect(im, cx - hw, y, hw * 2, 1, col)


static func _draw_tower(im: Image, x: int, ground_y: int, w: int, h: int, body: Color, win: Color, seed: int) -> void:
	if w < 3 or h < 4:
		return
	_rect(im, x, ground_y - h, w, h, body)
	_rect(im, x, ground_y - h, w, 1, Color8(mini(255, body.r8 + 28), mini(255, body.g8 + 28), mini(255, body.b8 + 32), 255))
	if _hashi(seed) % 3 == 0:
		_rect(im, x + w / 2, ground_y - h - 5, 1, 5, body)
	var y := ground_y - h + 3
	var rowi := 0
	while y < ground_y - 3:
		if (rowi + _hashi(seed + 2)) % 2 == 0:
			var xw := x + 1 + (rowi % 2) * mini(2, maxi(0, w - 3))
			if xw + 1 < x + w:
				_rect(im, xw, y, 1 if w < 7 else 2, 1, win)
		y += 3 + (_hashi(seed + rowi) % 2)
		rowi += 1


static func _paint_sky_strata(im: Image, vx: int, vw: int, horizon: int, k: float, desert: bool, scroll: int) -> void:
	# Three parallax ranges. Distant ridges take the full head-yaw scroll.
	var far_scroll := scroll + roundi(-k * 4200.0)
	var mid_scroll := roundi(float(scroll) * 0.62) + roundi(-k * 2400.0)
	var near_scroll := roundi(float(scroll) * 0.34) + roundi(-k * 1100.0)
	if desert:
		var far_body := Color8(186, 146, 124, 255)
		var far_cap := Color8(214, 176, 150, 255)
		var mid_body := Color8(142, 84, 56, 255)
		var mid_cap := Color8(176, 112, 74, 255)
		var near_body := Color8(104, 62, 42, 255)
		var near_cap := Color8(138, 86, 58, 255)
		for i in range(-3, 14):
			var spacing := 78
			var cx := vx + i * spacing + posmod(far_scroll, spacing)
			if cx < vx - 70 or cx > vx + vw + 70:
				continue
			var h := 5 + _hashi(i + 11) % 8
			var half := 16 + _hashi(i * 5 + 3) % 22
			_draw_peak(im, cx, horizon, half, h, far_body, far_cap)
		for i in range(-3, 16):
			var spacing := 52
			var cx := vx + i * spacing + posmod(mid_scroll, spacing)
			if cx < vx - 60 or cx > vx + vw + 60:
				continue
			var h := 10 + _hashi(i + 29) % 16
			var half := 10 + _hashi(i * 7 + 4) % 16
			_draw_peak(im, cx, horizon, half, h, mid_body, mid_cap)
		for i in range(-2, 18):
			var spacing := 36
			var cx := vx + i * spacing + posmod(near_scroll, spacing)
			if cx < vx - 40 or cx > vx + vw + 40:
				continue
			var h := 6 + _hashi(i + 41) % 9
			var half := 12 + _hashi(i * 3 + 8) % 10
			_draw_peak(im, cx, horizon + 1, half, h, near_body, near_cap)
		return
	var far_c := Color8(28, 36, 58, 255)
	var mid_c := Color8(18, 24, 40, 255)
	var near_c := Color8(12, 16, 28, 255)
	for i in range(-3, 18):
		var spacing := 64
		var cx := vx + i * spacing + posmod(far_scroll, spacing)
		if cx > vx - 50 and cx < vx + vw + 50:
			var h := 8 + _hashi(i + 17) % 14
			var half := 14 + _hashi(i * 4 + 2) % 18
			_draw_peak(im, cx, horizon, half, h, far_c, Color8(42, 54, 78, 255))
	var cursor := vx - 30 + posmod(mid_scroll, 23)
	var ti := 0
	while cursor < vx + vw + 40 and ti < 28:
		var tw := 7 + _hashi(ti + 6) % 16
		var th := 16 + _hashi(ti * 5 + 9) % 34
		var win := Color8(242, 186, 96, 255)
		var pick := _hashi(ti + 13) % 3
		if pick == 1:
			win = Color8(96, 210, 220, 255)
		elif pick == 2:
			win = Color8(255, 244, 210, 255)
		_draw_tower(im, cursor, horizon, tw, th, mid_c, win, ti + 4)
		cursor += tw + 3 + _hashi(ti + 21) % 12
		ti += 1
	cursor = vx - 20 + posmod(near_scroll, 17)
	ti = 0
	while cursor < vx + vw + 30 and ti < 20:
		var tw := 5 + _hashi(ti + 80) % 9
		var th := 8 + _hashi(ti * 3 + 2) % 12
		_draw_tower(im, cursor, horizon + 1, tw, th, near_c, Color8(180, 140, 72, 255), ti + 90)
		cursor += tw + 8 + _hashi(ti + 15) % 14
		ti += 1


static func _paint_sky(im: Image, vx: int, vy: int, vw: int, horizon: int, k: float, desert: bool, scroll: int = 0) -> void:
	var sky_h := maxi(1, horizon - vy)
	if desert:
		_rect(im, vx, vy, vw, sky_h, Color8(186, 118, 72, 255))
		_rect(im, vx, vy + sky_h / 2, vw, sky_h - sky_h / 2, Color8(232, 168, 102, 255))
		_rect(im, vx, horizon - 10, vw, 10, Color8(242, 196, 134, 255))
		_paint_sky_strata(im, vx, vw, horizon, k, true, scroll)
		_rect(im, vx, horizon, vw, 1, Color8(248, 214, 160, 255))
		return
	_rect(im, vx, vy, vw, sky_h, Color8(15, 22, 38, 255))
	_rect(im, vx, vy + sky_h / 2, vw, sky_h - sky_h / 2, Color8(24, 34, 56, 255))
	_rect(im, vx, horizon - 12, vw, 12, Color8(38, 52, 78, 255))
	_paint_sky_strata(im, vx, vw, horizon, k, false, scroll)
	_rect(im, vx, horizon, vw, 1, Color8(64, 86, 118, 255))


static func _paint_road(im: Image, vx: int, vw: int, max_y: int, horizon: int, vp_x: float, cam_x_m: float, cam_h: float, focal_px: float, k: float, s_ego: float, desert: bool, flow: float = 1.0) -> void:
	var edge_c := Color8(230, 234, 240, 255)
	var yellow_c := Color8(246, 206, 72, 255)
	var dash_c := Color8(226, 232, 238, 255)
	# Paved emergency shoulder outside the traveled lanes, then curb and dirt at ±9.4m.
	var shoulder_outer := ROAD_HALF_M + SHOULDER_PAVED_M
	for y in range(horizon + 1, max_y):
		var d := (focal_px * cam_h) / float(y - horizon)
		# 6m bands differ by 4 RGB so the asphalt reads as one continuous surface.
		# flow > 1 speeds the stripe phase (motorcycle chase) without moving landmarks.
		var band_s := s_ego * flow
		var band := int(floor((band_s + d) / 6.0))
		var stripe := posmod(band, 2) == 0
		var shoulder_c: Color
		var curb_c: Color
		var road_c: Color
		var paved_c: Color
		var track_c: Color
		if desert:
			shoulder_c = Color8(176, 126, 80, 255) if stripe else Color8(198, 148, 98, 255)
			curb_c = Color8(214, 200, 176, 255) if stripe else Color8(232, 220, 198, 255)
			road_c = Color8(52, 50, 54, 255) if stripe else Color8(56, 54, 58, 255)
			paved_c = Color8(40, 38, 42, 255) if stripe else Color8(44, 42, 46, 255)
			track_c = Color8(36, 34, 38, 255)
		else:
			shoulder_c = Color8(32, 44, 50, 255) if stripe else Color8(46, 58, 64, 255)
			curb_c = Color8(196, 62, 56, 255) if stripe else Color8(228, 232, 236, 255)
			road_c = Color8(24, 28, 38, 255) if stripe else Color8(28, 32, 42, 255)
			paved_c = Color8(16, 20, 28, 255) if stripe else Color8(20, 24, 32, 255)
			track_c = Color8(14, 16, 22, 255)
		_rect(im, vx, y, vw, 1, shoulder_c)
		_world_span(im, y, vp_x, cam_x_m, k, d, focal_px, -shoulder_outer, -ROAD_HALF_M, vx, vw, paved_c)
		_world_span(im, y, vp_x, cam_x_m, k, d, focal_px, ROAD_HALF_M, shoulder_outer, vx, vw, paved_c)
		_world_span(im, y, vp_x, cam_x_m, k, d, focal_px, -shoulder_outer - CURB_W_M, -shoulder_outer, vx, vw, curb_c)
		_world_span(im, y, vp_x, cam_x_m, k, d, focal_px, shoulder_outer, shoulder_outer + CURB_W_M, vx, vw, curb_c)
		_world_span(im, y, vp_x, cam_x_m, k, d, focal_px, -ROAD_HALF_M, ROAD_HALF_M, vx, vw, road_c)
		var half_edge := EDGE_W_M * 0.5
		_world_span(im, y, vp_x, cam_x_m, k, d, focal_px, -ROAD_HALF_M - half_edge, -ROAD_HALF_M + half_edge, vx, vw, edge_c)
		_world_span(im, y, vp_x, cam_x_m, k, d, focal_px, ROAD_HALF_M - half_edge, ROAD_HALF_M + half_edge, vx, vw, edge_c)
		var half_dash := DASH_W_M * 0.5
		if fposmod(band_s + d, DASH_PERIOD_M) < DASH_LEN_M:
			_world_span(im, y, vp_x, cam_x_m, k, d, focal_px, -DASH_X_M - half_dash, -DASH_X_M + half_dash, vx, vw, dash_c)
			_world_span(im, y, vp_x, cam_x_m, k, d, focal_px, DASH_X_M - half_dash, DASH_X_M + half_dash, vx, vw, dash_c)
		var half_yellow := YELLOW_W_M * 0.5
		_world_span(im, y, vp_x, cam_x_m, k, d, focal_px, -YELLOW_X_M - half_yellow, -YELLOW_X_M + half_yellow, vx, vw, yellow_c)
		_world_span(im, y, vp_x, cam_x_m, k, d, focal_px, YELLOW_X_M - half_yellow, YELLOW_X_M + half_yellow, vx, vw, yellow_c)
		if desert:
			# Nobody paints a road any more. The white lines are worn to patches and the yellow
			# down the middle is broken up, so the road reads as one that has been left a long time.
			var wear := int(abs(posmod(band_s + d, 26.0) - 13.0))
			if wear > 5:
				_world_span(im, y, vp_x, cam_x_m, k, d, focal_px, -DASH_X_M - half_dash, -DASH_X_M + half_dash, vx, vw, road_c)
				_world_span(im, y, vp_x, cam_x_m, k, d, focal_px, DASH_X_M - half_dash, DASH_X_M + half_dash, vx, vw, road_c)
			var gap := posmod(band_s + d, 37.0)
			if gap > 19.0:
				_world_span(im, y, vp_x, cam_x_m, k, d, focal_px, -YELLOW_X_M - half_yellow, -YELLOW_X_M + half_yellow, vx, vw, road_c)
				_world_span(im, y, vp_x, cam_x_m, k, d, focal_px, YELLOW_X_M - half_yellow, YELLOW_X_M + half_yellow, vx, vw, road_c)
		for lane_x in [LANE_INNER_M, -LANE_INNER_M, LANE_OUTER_M, -LANE_OUTER_M]:
			var sx := roundi(_screen_x(vp_x, float(lane_x), cam_x_m, k, d, focal_px))
			var x_start := maxi(sx - 1, vx)
			var x_end := mini(sx + 1, vx + vw)
			if x_end > x_start:
				_rect(im, x_start, y, x_end - x_start, 1, track_c)
		var s_point := s_ego + d
		var ramp_m := fposmod(s_point, ROUTE_CYCLE_M)
		var off_ramp := ramp_m >= 200.0 and ramp_m <= 248.0
		if off_ramp:
			var ramp_u := (ramp_m - 200.0) / 48.0
			var gore := ROAD_HALF_M + ramp_u * 3.4
			_world_span(im, y, vp_x, cam_x_m, k, d, focal_px, ROAD_HALF_M, gore, vx, vw, paved_c)
			if ramp_m < 206.0 or (ramp_m > 220.0 and ramp_m < 226.0):
				_world_span(im, y, vp_x, cam_x_m, k, d, focal_px, gore - 0.16, gore + 0.06, vx, vw, edge_c)
		if posmod(band, 5) == 2 and posmod(y, 3) == 0:
			var crack_c := Color8(28, 26, 30, 255) if desert else Color8(10, 12, 16, 255)
			var cx := vx + posmod(band * 37 + y * 3, maxi(8, vw - 8))
			_rect(im, cx, y, mini(7, vx + vw - cx), 1, crack_c)
		var along := fposmod(s_point, 80.0)
		if along > 36.0 and along < 39.2 and y > horizon + 16:
			var puddle := Color8(168, 196, 214, 255) if desert else Color8(64, 92, 118, 255)
			var px := roundi(_screen_x(vp_x, LANE_OUTER_M + 0.55, cam_x_m, k, d, focal_px))
			if px > vx and px < vx + vw - 8:
				_rect(im, px, y, 8, 1, puddle)
		if not desert and posmod(y + int(s_ego * 2.0), 11) == 0 and posmod(band, 4) == 1:
			var shimmer := Color8(78, 104, 128, 255)
			var shine_x := vx + posmod(band * 19 + y, maxi(8, vw - 6))
			_rect(im, shine_x, y, mini(5, vx + vw - shine_x), 1, shimmer)


static func _guard_post_h(d: float) -> int:
	if d <= 10.0:
		return 10
	if d <= 18.0:
		return 8
	if d <= 32.0:
		return 6
	return 4


static func _paint_guardrails(im: Image, vx: int, vw: int, max_y: int, horizon: int, vp_x: float, cam_x_m: float, focal_px: float, cam_h: float, k: float, s_ego: float, desert: bool = false) -> void:
	# Steel guardrail just outside the paved shoulder (posts on X = ±10.2m).
	var steel := Color8(186, 192, 200, 255)
	var dark := Color8(62, 68, 78, 255)
	# A road nobody keeps up has a rail that has rusted through in places: brown, and gone for
	# long stretches where something hit it.
	var rust := Color8(126, 82, 52, 255)
	var rust_dark := Color8(74, 48, 32, 255)
	var base_idx := int(floor(s_ego / GUARD_EVERY_M))
	for step in range(18, -1, -1):
		var s_post := float(base_idx + step) * GUARD_EVERY_M
		var d_post := s_post - s_ego
		if d_post < 3.5 or d_post > 70.0:
			continue
		var gy := _y_of_d(horizon, focal_px, cam_h, d_post)
		if gy <= horizon + 1 or gy >= max_y:
			continue
		var seg_idx := int(round(s_post / GUARD_EVERY_M))
		# Where the rail is gone: every third piece is missing, and half of what is left is
		# knocked down and hanging.
		var gone := false
		var leaning := 0
		if desert:
			gone = (seg_idx % 3) == 1
			leaning = -1 if (seg_idx % 4) == 2 else 0
		if gone:
			continue
		var rail_c := rust if desert else steel
		var rail_d := rust_dark if desert else dark
		var ph := _guard_post_h(d_post)
		var next_d := d_post + GUARD_EVERY_M
		var gy_far := _y_of_d(horizon, focal_px, cam_h, next_d)
		var ph_far := _guard_post_h(next_d)
		for side_sign in [-1, 1]:
			var side_x := float(side_sign) * POLE_X_M
			var x_near := roundi(_screen_x(vp_x, side_x, cam_x_m, k, d_post, focal_px))
			if x_near <= vx - 24 or x_near >= vx + vw + 24:
				continue
			var top := maxi(horizon + 1, gy - ph)
			var draw_h := gy - top
			if draw_h >= 2:
				_rect(im, x_near, top, 2, draw_h, rail_d)
				_rect(im, x_near, top, 1, draw_h, rail_c)
			var y_near := gy - ph + maxi(1, int(ph / 3))
			var y_far := gy_far - ph_far + maxi(1, int(ph_far / 3))
			if leaning != 0:
				# Half of it has fallen over and now leans along the road.
				y_far = y_near + maxi(2, (y_far - y_near) / 3)
			if y_near > horizon and y_far > horizon and gy_far < max_y:
				var x_far := roundi(_screen_x(vp_x, side_x, cam_x_m, k, next_d, focal_px))
				_line(im, x_near, y_near, x_far, y_far, rail_c)
				_line(im, x_near, y_near + 1, x_far, y_far + 1, rail_d)


static func _paint_poles(im: Image, vx: int, vw: int, max_y: int, horizon: int, vp_x: float, cam_x_m: float, focal_px: float, cam_h: float, k: float, s_ego: float, desert: bool) -> void:
	var base_idx := int(floor(s_ego / POLE_EVERY_M))
	for step in range(7, -1, -1):
		var s_pole := float(base_idx + step) * POLE_EVERY_M
		var d_pole := s_pole - s_ego
		if d_pole < 4.0 or d_pole > 140.0:
			continue
		var gy := _y_of_d(horizon, focal_px, cam_h, d_pole)
		if gy <= horizon or gy >= max_y:
			continue
		var lod := 3
		if d_pole > 70.0:
			lod = 0
		elif d_pole > 42.0:
			lod = 1
		elif d_pole > 22.0:
			lod = 2
		var seg_idx := int(round(s_pole / POLE_EVERY_M))
		var lx := roundi(_screen_x(vp_x, -POLE_X_M, cam_x_m, k, d_pole, focal_px))
		var rx := roundi(_screen_x(vp_x, POLE_X_M, cam_x_m, k, d_pole, focal_px))
		if lx > vx - 36 and lx < vx + vw + 36:
			_draw_roadside_lod(im, lx, gy, -1, lod, seg_idx, desert)
		if rx > vx - 36 and rx < vx + vw + 36:
			_draw_roadside_lod(im, rx, gy, 1, lod, seg_idx, desert)


static func _collect_traffic(cyc: float, s_ego: float, desert: bool, traffic_pack: Dictionary) -> Array:
	var items: Array = []
	var d_lead := _lead_distance(cyc)
	var outer_w := 2.10 if desert else 2.00
	var outer_key := "van_rear" if desert else "suv_rear"
	var spacing := 0.0
	while spacing < 180.0:
		var d_outer := d_lead + spacing
		if d_outer >= 6.0 and d_outer <= 90.0:
			items.append({
				"d": d_outer,
				"x": LANE_OUTER_M,
				"w": outer_w,
				"spr": _pack_image(traffic_pack, outer_key),
				"oncoming": false,
			})
		elif d_outer <= -1.2 and d_outer >= -80.0:
			# Passed traffic. d < 0 is drawn only inside the rear-facing mirrors.
			items.append({
				"d": d_outer,
				"x": LANE_OUTER_M,
				"w": outer_w,
				"spr": _pack_image(traffic_pack, "sedan_front"),
				"oncoming": false,
				"behind": true,
			})
		spacing += 90.0
	var d_inner := 48.0
	if d_inner >= 6.0 and d_inner <= 90.0:
		items.append({
			"d": d_inner,
			"x": LANE_INNER_M,
			"w": 1.85,
			"spr": _pack_image(traffic_pack, "sedan_rear"),
			"oncoming": false,
		})
	var phase := 0.0
	while phase < 80.0:
		var d_on := 95.0 - fposmod(s_ego * 2.0 + phase, 89.0)
		if d_on >= 6.0 and d_on <= 90.0:
			var x_on := -LANE_INNER_M if phase < 20.0 else -LANE_OUTER_M
			items.append({
				"d": d_on,
				"x": x_on,
				"w": 1.85,
				"spr": _pack_image(traffic_pack, "sedan_front"),
				"oncoming": true,
			})
		phase += 44.5
	items.sort_custom(func(a, b): return float(a["d"]) > float(b["d"]))
	return items


static func _ahead_distance(s_ego: float, mile: float) -> float:
	var best := -1.0
	for cycle in range(-1, 4):
		var d := mile + float(cycle) * ROUTE_CYCLE_M - s_ego
		if d >= 6.0 and (best < 0.0 or d < best):
			best = d
	return best


static func _milepost_items(s_ego: float, spec: Dictionary) -> Array:
	# A road that nobody keeps up any more has no gantries over it and no overpass beside it.
	# Those belong to a highway that still belongs to somebody.
	if str(spec.get("road_env", "urban_night")) == "desert_day":
		return []
	var marks: Array = [
		{"s": MILE_GANTRY_M, "kind": "gantry"},
		{"s": MILE_OVERPASS_M, "kind": "overpass"},
		{"s": MILE_TUNNEL_M, "kind": "tunnel"},
	]
	var segs = spec.get("route_segments", [])
	if segs is Array:
		for seg in segs:
			if not (seg is Dictionary):
				continue
			var kind := str(seg.get("landmark", ""))
			if kind == "":
				kind = str(seg.get("kind", ""))
			if kind != "gantry" and kind != "arch" and kind != "overpass" and kind != "tunnel":
				continue
			if kind == "arch":
				kind = "gantry"
			var mile := float(seg.get("s", seg.get("s0", -1.0)))
			if mile < 0.0:
				continue
			marks.append({"s": mile, "kind": kind})
	var items: Array = []
	for mark in marks:
		var d := _ahead_distance(s_ego, float(mark["s"]))
		if d >= 6.0:
			items.append({
				"d": d,
				"kind": str(mark["kind"]),
				"struct": true,
				"x": 0.0,
				"w": 0.0,
				"spr": null,
				"oncoming": false,
			})
	return items


static func _draw_milepost(im: Image, max_y: int, horizon: int, vp_x: float, cam_x_m: float, focal_px: float, cam_h: float, k: float, d: float, desert: bool, kind: String) -> void:
	if d < 6.0 or d > 190.0:
		return
	var y_ground := _y_of_d(horizon, focal_px, cam_h, d)
	if y_ground <= horizon + 2 or y_ground >= max_y + 10:
		return
	var span := focal_px / d
	# No clamp to the top of the frame: close up, what is overhead leaves through the top edge.
	# Held at the edge, the sign of a gantry stayed hanging in the sky after its posts had gone.
	var deck_y := y_ground - maxi(5, roundi(5.6 * span))
	var x_l := roundi(_screen_x(vp_x, -11.2, cam_x_m, k, d, focal_px))
	var x_r := roundi(_screen_x(vp_x, 11.2, cam_x_m, k, d, focal_px))
	if x_r < x_l + 6:
		return
	var thick := clampi(roundi(0.42 * span), 2, 8)
	var stone := Color8(168, 118, 74, 255) if desert else Color8(64, 76, 90, 255)
	var stone_hi := Color8(214, 168, 112, 255) if desert else Color8(148, 164, 176, 255)
	var shade := Color8(96, 62, 40, 255) if desert else Color8(22, 28, 38, 255)
	var sign := Color8(64, 92, 80, 255) if desert else Color8(36, 120, 78, 255)
	if kind == "tunnel":
		var wall := maxi(3, thick + 1)
		var mouth_h := maxi(8, y_ground - deck_y)
		_rect(im, x_l, deck_y, wall, mouth_h, shade)
		_rect(im, x_r - wall, deck_y, wall, mouth_h, shade)
		_rect(im, x_l, deck_y, x_r - x_l, thick + 2, stone)
		_rect(im, x_l, deck_y, x_r - x_l, 1, stone_hi)
		var inner_w := x_r - x_l - wall * 2
		if inner_w > 4:
			_rect(im, x_l + wall, deck_y + thick + 2, inner_w, maxi(2, thick), Color8(6, 8, 12, 255))
		return
	if kind == "overpass":
		var slab := maxi(3, thick + 2)
		_rect(im, x_l, deck_y, x_r - x_l, slab, stone)
		_rect(im, x_l, deck_y, x_r - x_l, 1, stone_hi)
		_rect(im, x_l, deck_y + slab, x_r - x_l, maxi(1, slab / 3), shade)
		_rect(im, x_l, deck_y - maxi(2, slab / 2), x_r - x_l, 2, stone_hi)
		if span > 4.0:
			var pier := roundi(_screen_x(vp_x, 0.0, cam_x_m, k, d, focal_px))
			_rect(im, pier - 1, deck_y + slab, 3, maxi(2, y_ground - deck_y - slab), shade)
		return
	# A sign bridge: two posts, a beam across and a road sign on the beam over the driving lanes.
	# Solid steel, much darker than the sky, in real proportions (posts half a metre, beam under a
	# metre, sign 5 m by 1.6 m). Thin sky-coloured lines with a bright bar read as something on
	# the screen, not as something standing by the road.
	var steel := Color8(62, 48, 44, 255) if desert else Color8(38, 46, 58, 255)
	var steel_hi := Color8(122, 92, 70, 255) if desert else Color8(110, 124, 138, 255)
	var post_w := clampi(roundi(0.5 * span), 2, 16)
	var beam_h := clampi(roundi(0.8 * span), 2, 22)
	_rect(im, x_l, deck_y, post_w, maxi(2, y_ground - deck_y), steel)
	_rect(im, x_r - post_w, deck_y, post_w, maxi(2, y_ground - deck_y), steel)
	_rect(im, x_l, deck_y, x_r - x_l, beam_h, steel)
	_rect(im, x_l, deck_y, x_r - x_l, 1, steel_hi)
	if post_w >= 4:
		_rect(im, x_l, deck_y, 1, maxi(2, y_ground - deck_y), steel_hi)
		_rect(im, x_r - post_w, deck_y, 1, maxi(2, y_ground - deck_y), steel_hi)
	var sign_w := maxi(6, roundi(5.0 * span))
	var sign_h := maxi(3, roundi(1.6 * span))
	var sign_x := (x_l + x_r) / 2 + (x_r - x_l) / 4 - sign_w / 2
	var sign_y := deck_y + beam_h / 2 - sign_h / 2
	_rect(im, sign_x - 1, sign_y - 1, sign_w + 2, sign_h + 2, steel)
	_rect(im, sign_x, sign_y, sign_w, sign_h, sign)
	if sign_h >= 6:
		# Two lines of lettering, worn.
		var ink := Color8(196, 190, 160, 255) if desert else Color8(214, 232, 220, 255)
		var line_h := maxi(1, sign_h / 6)
		_rect(im, sign_x + sign_w / 8, sign_y + sign_h / 4, sign_w * 5 / 8, line_h, ink)
		_rect(im, sign_x + sign_w / 8, sign_y + sign_h * 5 / 8, sign_w * 3 / 8, line_h, ink)


static func _paint_traffic(im: Image, max_y: int, horizon: int, vp_x: float, cam_x_m: float, focal_px: float, cam_h: float, k: float, s_ego: float, cyc: float, desert: bool, traffic_pack: Dictionary, spec: Dictionary) -> void:
	var items: Array = _collect_traffic(cyc, s_ego, desert, traffic_pack)
	for post in _milepost_items(s_ego, spec):
		items.append(post)
	items.sort_custom(func(a, b): return float(a["d"]) > float(b["d"]))
	for item in items:
		if bool(item.get("struct", false)):
			_draw_milepost(im, max_y, horizon, vp_x, cam_x_m, focal_px, cam_h, k, float(item["d"]), desert, str(item.get("kind", "gantry")))
			continue
		# "traffic": false is an empty road: mileposts stay, the civilian cars do not.
		if str(spec.get("mode", "")) == "suv_chase" or not bool(spec.get("traffic", true)):
			continue
		var d := float(item["d"])
		if d < 2.0:
			continue
		var world_x := float(item["x"])
		var real_w := float(item["w"])
		var cx := roundi(_screen_x(vp_x, world_x, cam_x_m, k, d, focal_px))
		var cy := _y_of_d(horizon, focal_px, cam_h, d)
		var tw := maxi(1, roundi(real_w * focal_px / maxf(d, 0.05)))
		var spr: Image = item["spr"]
		var th := maxi(1, roundi(float(tw) * 0.62))
		if spr != null and not spr.is_empty() and spr.get_width() > 0:
			th = maxi(1, roundi(float(tw) * float(spr.get_height()) / float(spr.get_width())))
		_draw_traffic_car(im, cx, cy, tw, th, spr, bool(item["oncoming"]), max_y)


static func _paint_lead_car(im: Image, max_y: int, horizon: int, vp_x: float, cam_x_m: float, focal_px: float, cam_h: float, k: float, spec: Dictionary, frame_index: int, traffic_pack: Dictionary) -> void:
	# The one vehicle this shot is about, ahead in the lane:
	# spec.lead_car = {sprite, x_m, w_m, ahead_m | ahead_keyframes [{frame, value}]}.
	var lead = spec.get("lead_car", {})
	if not (lead is Dictionary) or lead.is_empty():
		return
	var d := float(lead.get("ahead_m", 30.0))
	var keys = lead.get("ahead_keyframes", [])
	if keys is Array and not keys.is_empty():
		d = _keyframes_value(keys, frame_index, d)
	if d < 2.0:
		return
	var spr: Image = _pack_image(traffic_pack, str(lead.get("sprite", "suv_rear")))
	if spr == null or spr.is_empty() or spr.get_width() <= 0:
		return
	var cx := roundi(_screen_x(vp_x, float(lead.get("x_m", LANE_INNER_M)), cam_x_m, k, d, focal_px))
	var cy := _y_of_d(horizon, focal_px, cam_h, d)
	var tw := maxi(1, roundi(float(lead.get("w_m", 1.95)) * focal_px / d))
	var th := maxi(1, roundi(float(tw) * float(spr.get_height()) / float(spr.get_width())))
	_draw_traffic_car(im, cx, cy, tw, th, spr, false, max_y)


static func _rear_frame_count(vehicle_pack: Dictionary, sheet: Image) -> int:
	# Pack wins when present. Otherwise a width divisible by 7 is a 7-frame sheet.
	var hinted := int(vehicle_pack.get("rear_frames", 0))
	if hinted >= 1:
		return hinted
	if sheet != null and sheet.get_width() % 7 == 0:
		return 7
	return 5


static func _draw_fallback_bike(im: Image, cx: int, ground_y: int) -> void:
	_rect(im, cx - 4, ground_y - 30, 8, 12, Color8(48, 52, 60, 255))
	_rect(im, cx - 11, ground_y - 18, 22, 8, Color8(32, 34, 40, 255))
	_rect(im, cx - 8, ground_y - 10, 5, 10, Color8(16, 16, 18, 255))
	_rect(im, cx + 4, ground_y - 10, 5, 10, Color8(16, 16, 18, 255))


static func _paint_taillight_trail(im: Image, bike_cx: int, bike_ground_y: int, speed_mps: float, frame_index: int) -> void:
	var reach := clampi(roundi(speed_mps * 0.55), 6, 28)
	var steps := maxi(3, reach / 3)
	for i in range(steps):
		var y := bike_ground_y - 16 - i * 3 + posmod(frame_index + i, 2)
		var fade := 1.0 - float(i) / float(steps)
		var red := Color8(clampi(roundi(220.0 * fade), 0, 255), clampi(roundi(28.0 * fade), 0, 255), clampi(roundi(18.0 * fade), 0, 255), 255)
		var spread := i / 2
		_rect(im, bike_cx - 8 - spread, y, 3, 2, red)
		_rect(im, bike_cx + 5 + spread, y, 3, 2, red)


static func _paint_chase_bike(im: Image, max_y: int, horizon: int, vp_x: float, veh_x_m: float, cam_x_m: float, focal_px: float, cam_h: float, k: float, lean_deg: float, vehicle_pack: Dictionary, speed_mps: float = 0.0, frame_index: int = 0) -> void:
	# 235px * 1.05m / 2.75m = 90px below the horizon, so the tire sits on that road scanline.
	var bike_ground_y := clampi(_y_of_d(horizon, focal_px, cam_h, BIKE_FOLLOW_M), horizon + 60, max_y - 8)
	var bike_cx := roundi(_screen_x(vp_x, veh_x_m, cam_x_m, k, BIKE_FOLLOW_M, focal_px))
	# Grounded rear-tire shadow under the lean. It widens a little with speed.
	var lean_px := roundi(sin(deg_to_rad(lean_deg)) * 14.0)
	var shadow_x := bike_cx - 16 + mini(0, lean_px)
	var shadow_w := 32 + absi(lean_px) + mini(12, roundi(speed_mps * 0.12))
	_rect(im, shadow_x, bike_ground_y - 1, shadow_w, 3, Color8(12, 12, 16, 255))
	_rect(im, bike_cx - 7 + int(lean_px / 4), bike_ground_y, 14, 2, Color8(4, 4, 6, 255))
	_paint_taillight_trail(im, bike_cx, bike_ground_y, speed_mps, frame_index)
	var rear_sheet := _pack_image(vehicle_pack, "rear_sheet")
	if rear_sheet != null and not rear_sheet.is_empty():
		var n_frames := _rear_frame_count(vehicle_pack, rear_sheet)
		var cell_w := rear_sheet.get_width() / n_frames
		var cell_h := rear_sheet.get_height()
		if cell_w >= 2 and cell_h >= 2:
			var lean_idx := _frame_from_deg(lean_deg, n_frames, 1.8)
			var src_w := mini(cell_w, rear_sheet.get_width() - lean_idx * cell_w)
			_blend_clipped(im, rear_sheet, Rect2i(lean_idx * cell_w, 0, src_w, cell_h), Vector2i(bike_cx - cell_w / 2, bike_ground_y - cell_h))
			return
	var rear := _pack_image(vehicle_pack, "rear")
	if rear != null and not rear.is_empty():
		_blend_clipped(im, rear, Rect2i(0, 0, rear.get_width(), rear.get_height()), Vector2i(bike_cx - rear.get_width() / 2, bike_ground_y - rear.get_height()))
		return
	_draw_fallback_bike(im, bike_cx, bike_ground_y)


static func _paint_rain(im: Image, vx: int, vy: int, vw: int, frame_index: int, clip_y: int) -> void:
	var rain_c := Color8(176, 214, 232, 255)
	var span := maxi(8, clip_y - vy - 8)
	for r in range(30):
		var rx := vx + 8 + ((r * 67 + frame_index * 3) % maxi(10, vw - 16))
		var ry := vy + 6 + ((r * 43 + frame_index * 5) % span)
		if ry < clip_y:
			_plot(im, rx, ry, rain_c)


static func _draw_wiper(im: Image, px: int, py: int, ang: float, length: int, clip_y: int) -> void:
	var reach := float(length)
	var tx := px + roundi(sin(ang) * reach)
	var ty := py - roundi(cos(ang) * reach * 0.72)
	var mx := px + roundi(sin(ang) * reach * 0.45)
	var my := py - roundi(cos(ang) * reach * 0.32)
	_thick_line_above(im, px, py, tx, ty, 1, Color8(14, 18, 26, 255), clip_y)
	_line_above(im, px, py, mx, my, Color8(148, 168, 186, 255), clip_y)


static func _paint_wipers(im: Image, vehicle_pack: Dictionary, vx: int, vy: int, vw: int, frame_index: int, clip_y: int, portrait: bool) -> void:
	var length := int(vehicle_pack.get("wiper_len", 36 if portrait else 84))
	if length < 4:
		length = 4
	var ang := -0.78 + 0.74 * sin(float(frame_index) * 0.22)
	var left := Vector2i(vx + roundi(float(vw) * 0.26), clip_y)
	var right := Vector2i(vx + roundi(float(vw) * 0.62), clip_y)
	var pivots = vehicle_pack.get("wiper_pivots", [])
	if pivots is Array and pivots.size() >= 2:
		if pivots[0] is Array and pivots[0].size() >= 2:
			left = Vector2i(vx + int(pivots[0][0]), vy + int(pivots[0][1]))
		if pivots[1] is Array and pivots[1].size() >= 2:
			right = Vector2i(vx + int(pivots[1][0]), vy + int(pivots[1][1]))
	_draw_wiper(im, left.x, left.y, ang, length, clip_y)
	_draw_wiper(im, right.x, right.y, ang, length, clip_y)


static func _mask_open(mask: Image, origin_x: int, origin_y: int, x: int, y: int) -> bool:
	if mask == null:
		return true
	var mx := x - origin_x
	var my := y - origin_y
	if mx < 0 or my < 0 or mx >= mask.get_width() or my >= mask.get_height():
		return false
	var sample := mask.get_pixel(mx, my)
	return sample.a8 >= 128 or sample.r8 >= 128


static func _plot_masked(im: Image, mask: Image, origin_x: int, origin_y: int, x: int, y: int, color: Color) -> void:
	if _mask_open(mask, origin_x, origin_y, x, y):
		_plot(im, x, y, color)


static func _line_masked(im: Image, mask: Image, origin_x: int, origin_y: int, x0: int, y0: int, x1: int, y1: int, color: Color) -> void:
	var steps := maxi(absi(x1 - x0), absi(y1 - y0))
	for i in range(steps + 1):
		var t := float(i) / float(maxi(1, steps))
		var x := roundi(lerpf(float(x0), float(x1), t))
		var y := roundi(lerpf(float(y0), float(y1), t))
		_plot_masked(im, mask, origin_x, origin_y, x, y, color)


static func _thick_line_masked(im: Image, mask: Image, origin_x: int, origin_y: int, x0: int, y0: int, x1: int, y1: int, radius: int, color: Color) -> void:
	var steps := maxi(absi(x1 - x0), absi(y1 - y0))
	for i in range(steps + 1):
		var t := float(i) / float(maxi(1, steps))
		var px := roundi(lerpf(float(x0), float(x1), t))
		var py := roundi(lerpf(float(y0), float(y1), t))
		for oy in range(-radius, radius + 1):
			for ox in range(-radius, radius + 1):
				_plot_masked(im, mask, origin_x, origin_y, px + ox, py + oy, color)


static func _draw_gauge_needle(im: Image, cx: int, cy: int, radius: int, norm_val: float, needle_col: Color, min_deg: float, max_deg: float, mask: Image, origin_x: int, origin_y: int) -> void:
	var r := maxi(4, radius)
	var ang := lerpf(deg_to_rad(min_deg), deg_to_rad(max_deg), clampf(norm_val, 0.0, 1.0))
	var nx := cx + roundi(cos(ang) * float(r - 1))
	var ny := cy + roundi(sin(ang) * float(r - 1))
	_thick_line_masked(im, mask, origin_x, origin_y, cx, cy, nx, ny, 1, Color8(16, 18, 24, 255))
	_line_masked(im, mask, origin_x, origin_y, cx, cy, nx, ny, needle_col)
	for oy in range(-1, 1):
		for ox in range(-1, 1):
			_plot_masked(im, mask, origin_x, origin_y, cx + ox, cy + oy, Color8(232, 238, 246, 255))


static func _dial_entries(vehicle_pack: Dictionary) -> Array:
	var raw = vehicle_pack.get("dials", [])
	if raw is Array and raw.size() > 0:
		return raw
	var built: Array = []
	if vehicle_pack.has("tacho_dial") and vehicle_pack["tacho_dial"] is Array:
		var tacho: Array = vehicle_pack["tacho_dial"]
		if tacho.size() >= 3:
			built.append({
				"kind": "rpm",
				"cx": int(tacho[0]),
				"cy": int(tacho[1]),
				"r": int(tacho[2]),
				"color": "#ff7048",
				"min_deg": 140,
				"max_deg": 400,
			})
	if vehicle_pack.has("speedo_dial") and vehicle_pack["speedo_dial"] is Array:
		var speedo: Array = vehicle_pack["speedo_dial"]
		if speedo.size() >= 3:
			built.append({
				"kind": "speed",
				"cx": int(speedo[0]),
				"cy": int(speedo[1]),
				"r": int(speedo[2]),
				"color": "#ecf8ff",
				"min_deg": 140,
				"max_deg": 400,
			})
	return built


static func _paint_dials(im: Image, dials: Array, vx: int, vy: int, rpm_norm: float, speed_norm: float, mask: Image) -> void:
	for entry in dials:
		if not (entry is Dictionary):
			continue
		var dial: Dictionary = entry
		var kind := str(dial.get("kind", "speed"))
		var norm := rpm_norm if kind == "rpm" else speed_norm
		var fallback := Color8(255, 112, 72, 255) if kind == "rpm" else Color8(236, 248, 255, 255)
		var col := Color.from_string(str(dial.get("color", "")), fallback)
		var min_deg := float(dial.get("min_deg", 140.0))
		var max_deg := float(dial.get("max_deg", 400.0))
		var cx := vx + roundi(float(dial.get("cx", 0)))
		var cy := vy + roundi(float(dial.get("cy", 0)))
		var radius := roundi(float(dial.get("r", 7)))
		_draw_gauge_needle(im, cx, cy, radius, norm, col, min_deg, max_deg, mask, vx, vy)


static func _draw_tft_digits(im: Image, vx: int, vy: int, rect_arr: Array, kmh: int, color: Color) -> void:
	if rect_arr.size() < 4:
		return
	var tx := vx + int(rect_arr[0])
	var ty := vy + int(rect_arr[1])
	var tw := int(rect_arr[2])
	var th := int(rect_arr[3])
	if tw < 6 or th < 6:
		return
	var text := str(clampi(kmh, 0, 999))
	var scale := 1
	if th >= 12 and tw >= text.length() * 8:
		scale = 2
	var gw := text.length() * 4 * scale
	var gh := 5 * scale
	_digits(im, text, tx + maxi(0, (tw - gw) / 2), ty + maxi(0, (th - gh) / 2), color, scale)


static func _draw_tft_slot(im: Image, x: int, y: int, kmh: int, color: Color) -> void:
	# 3x5 glyphs with a 1px gap: 11x5, seated on the erased LCD digits.
	var text := "%03d" % clampi(kmh, 0, 999)
	_rect(im, x, y, 11, 5, Color8(26, 43, 62, 255))
	_digits(im, text, x, y, color, 1)


static func _signal_xy(vehicle_pack: Dictionary, vx: int, vy: int, mode: String) -> Vector2i:
	var fallback_x := 87
	var fallback_y := 110
	if mode != "car_fpv":
		fallback_x = 160
		fallback_y = 62
	var arr = vehicle_pack.get("cluster_signal_pos", [fallback_x, fallback_y])
	if arr is Array and arr.size() >= 2:
		return Vector2i(vx + int(arr[0]), vy + int(arr[1]))
	return Vector2i(vx + fallback_x, vy + fallback_y)


static func _draw_turn_signal(im: Image, cx: int, cy: int, signal_dir: int, frame_index: int) -> void:
	if signal_dir == 0 or (frame_index / 4) % 2 != 0:
		return
	var col := Color8(92, 246, 132, 255)
	if signal_dir < 0:
		_rect(im, cx - 8, cy, 4, 2, col)
		_line(im, cx - 10, cy + 1, cx - 7, cy - 2, col)
		_line(im, cx - 10, cy + 1, cx - 7, cy + 3, col)
	else:
		_rect(im, cx + 4, cy, 4, 2, col)
		_line(im, cx + 10, cy + 1, cx + 7, cy - 2, col)
		_line(im, cx + 10, cy + 1, cx + 7, cy + 3, col)


static func _draw_wheel_sheet(im: Image, vehicle_pack: Dictionary, vx: int, vy: int, steer_deg: float) -> void:
	var rot := _pack_image(vehicle_pack, "wheel_rot_sheet")
	var legacy := _pack_image(vehicle_pack, "wheel_sheet")
	var sheet: Image = null
	var using_rot := false
	if rot != null and not rot.is_empty():
		sheet = rot
		using_rot = true
	elif legacy != null and not legacy.is_empty():
		sheet = legacy
	if sheet == null:
		return
	var n_w := 5
	if vehicle_pack.has("wheel_frames"):
		n_w = maxi(1, int(vehicle_pack["wheel_frames"]))
	elif not using_rot and sheet.get_width() % 5 != 0 and sheet.get_width() % 7 == 0:
		n_w = 7
	var wc_w := sheet.get_width() / maxi(1, n_w)
	var wc_h := sheet.get_height()
	if wc_w < 2 or wc_h < 2:
		return
	var idx := _frame_from_deg(steer_deg, n_w, 2.0)
	var wpos = vehicle_pack.get("wheel_pos", [86, 140])
	var wcx := 86
	var wcy := 140
	if wpos is Array and wpos.size() >= 2:
		wcx = int(wpos[0])
		wcy = int(wpos[1])
	var src_w := mini(wc_w, sheet.get_width() - idx * wc_w)
	_blend_clipped(im, sheet, Rect2i(idx * wc_w, 0, src_w, wc_h), Vector2i(vx + wcx - wc_w / 2, vy + wcy - wc_h / 2))


static func _draw_hands_sheet(im: Image, vehicle_pack: Dictionary, vx: int, vy: int, steer_deg: float) -> void:
	var sheet := _pack_image(vehicle_pack, "hands_rot_sheet")
	if sheet == null or sheet.is_empty():
		return
	var n_h := 5
	if vehicle_pack.has("hands_frames"):
		n_h = maxi(1, int(vehicle_pack["hands_frames"]))
	var cell_w := sheet.get_width() / maxi(1, n_h)
	var cell_h := sheet.get_height()
	if cell_w < 2 or cell_h < 2:
		return
	# Same steer-to-index mapping as the wheel (deadzone 2°, hands_frames default 5).
	var idx := _frame_from_deg(steer_deg, n_h, 2.0)
	var hpos = vehicle_pack.get("hands_pos", vehicle_pack.get("wheel_pos", [86, 140]))
	var hcx := 86
	var hcy := 140
	if hpos is Array and hpos.size() >= 2:
		hcx = int(hpos[0])
		hcy = int(hpos[1])
	var src_w := mini(cell_w, sheet.get_width() - idx * cell_w)
	_blend_clipped(im, sheet, Rect2i(idx * cell_w, 0, src_w, cell_h), Vector2i(vx + hcx - cell_w / 2, vy + hcy - cell_h / 2))


static func _draw_wheel_hands_composite(im: Image, vehicle_pack: Dictionary, vx: int, vy: int, steer_deg: float) -> bool:
	var sheet := _pack_image(vehicle_pack, "wheel_hands_rot_sheet")
	if sheet == null or sheet.is_empty():
		return false
	var n_f := 5
	if vehicle_pack.has("wheel_hands_frames"):
		n_f = maxi(1, int(vehicle_pack["wheel_hands_frames"]))
	var cell_w := sheet.get_width() / maxi(1, n_f)
	var cell_h := sheet.get_height()
	if cell_w < 2 or cell_h < 2:
		return false
	var idx := _frame_from_deg(steer_deg, n_f, 2.0)
	var wpos = vehicle_pack.get("wheel_hands_pos", vehicle_pack.get("wheel_pos", [86, 140]))
	var wcx := 86
	var wcy := 140
	if wpos is Array and wpos.size() >= 2:
		wcx = int(wpos[0])
		wcy = int(wpos[1])
	var src_w := mini(cell_w, sheet.get_width() - idx * cell_w)
	_blend_clipped(im, sheet, Rect2i(idx * cell_w, 0, src_w, cell_h), Vector2i(vx + wcx - cell_w / 2, vy + wcy - cell_h / 2))
	return true


static func _paint_photo_hud(im: Image, vehicle_pack: Dictionary, mode: String, vx: int, vy: int, frame_index: int, signal_dir: int, steer_deg: float, rpm_norm: float, speed_norm: float, kmh: int, lean_dx: int = 0, vib: int = 0) -> void:
	var mask := _pack_image(vehicle_pack, "dial_mask")
	if mask != null and mask.is_empty():
		mask = null
	# Cockpit photo and dial_mask share origin (vx, vy + vib); mask samples are (px - vx, py - (vy + vib)).
	var origin_y := vy + vib
	var dials := _dial_entries(vehicle_pack)
	if mode == "moto_fpv" and dials.is_empty():
		var digit := Color.from_string(str(vehicle_pack.get("tft_digit_color", "#dcf4ff")), Color8(220, 244, 255, 255))
		var slot = vehicle_pack.get("tft_digits_rect_px", [])
		if vehicle_pack.has("tft_digits_rect_px") and slot is Array and slot.size() >= 4 and int(slot[2]) > 0 and int(slot[3]) > 0:
			_draw_tft_slot(im, vx + int(slot[0]) + lean_dx, vy + int(slot[1]) + vib, kmh, digit)
		else:
			var tft = vehicle_pack.get("tft_screen_rect", vehicle_pack.get("tft_rect", []))
			if tft is Array and tft.size() >= 4:
				_draw_tft_digits(im, vx, origin_y, tft, kmh, digit)
	else:
		_paint_dials(im, dials, vx, origin_y, rpm_norm, speed_norm, mask)
	# The indicator lamp belongs to a spot on this vehicle's own cluster. A pack that does not say
	# where that is gets no lamp, rather than one blinking at a default spot in mid-air.
	if vehicle_pack.has("cluster_signal_pos"):
		var sig := _signal_xy(vehicle_pack, vx, origin_y, mode)
		_draw_turn_signal(im, sig.x, sig.y, signal_dir, frame_index)
	if mode == "car_fpv":
		if not _draw_wheel_hands_composite(im, vehicle_pack, vx, origin_y, steer_deg):
			_draw_wheel_sheet(im, vehicle_pack, vx, origin_y, steer_deg)
			_draw_hands_sheet(im, vehicle_pack, vx, origin_y, steer_deg)


static func _draw_wheel_and_hands(im: Image, wheel_cx: int, wheel_cy: int, max_y: int, steer_angle: float) -> void:
	var spoke_tilt := clampf(steer_angle, -0.75, 0.75)
	_circle_outline(im, wheel_cx, wheel_cy, 29.0, 23.0, 0.22, Color8(12, 16, 24, 255))
	_circle_outline(im, wheel_cx, wheel_cy, 27.0, 21.0, 0.14, Color8(72, 86, 98, 255))
	var top_ang := -PI * 0.5 + spoke_tilt
	_rect(im, wheel_cx + roundi(cos(top_ang) * 27.0) - 2, wheel_cy + roundi(sin(top_ang) * 21.0) - 1, 5, 3, Color8(232, 72, 68, 255))
	var lx := wheel_cx + roundi(cos(PI + spoke_tilt) * 25.0)
	var ly := wheel_cy + roundi(sin(PI + spoke_tilt) * 19.0)
	var rx := wheel_cx + roundi(cos(spoke_tilt) * 25.0)
	var ry := wheel_cy + roundi(sin(spoke_tilt) * 19.0)
	_line(im, wheel_cx, wheel_cy, lx, ly, Color8(94, 112, 124, 255))
	_line(im, wheel_cx, wheel_cy, rx, ry, Color8(94, 112, 124, 255))
	_line(im, wheel_cx, wheel_cy, wheel_cx + roundi(sin(-spoke_tilt) * 15.0), wheel_cy + 18, Color8(62, 74, 86, 255))
	_rect(im, wheel_cx - 8, wheel_cy - 5, 16, 10, Color8(26, 32, 42, 255))
	_rect(im, wheel_cx - 3, wheel_cy - 2, 6, 4, Color8(232, 176, 88, 255))
	_thick_line_above(im, lx - 2, ly + 4, wheel_cx - 38, max_y, 3, Color8(48, 54, 64, 255), max_y + 8)
	_thick_line_above(im, rx + 2, ry + 4, wheel_cx + 38, max_y, 3, Color8(48, 54, 64, 255), max_y + 8)
	for hpt in [[lx, ly], [rx, ry]]:
		var hx := int(hpt[0])
		var hy := int(hpt[1])
		_rect(im, hx - 5, hy - 4, 10, 9, Color8(18, 20, 26, 255))
		_rect(im, hx - 4, hy - 3, 8, 7, Color8(56, 62, 74, 255))
		_rect(im, hx - 2, hy - 2, 4, 2, Color8(142, 154, 170, 255))


static func _blit_rolled_world(dst: Image, src: Image, vx: int, vy: int, vw: int, vh: int, roll_deg: float, overscan: int) -> void:
	# Nearest-neighbor inverse rotation. Positive roll_deg is clockwise (y-down).
	# The overscan image is the source, so the viewport never samples empty corners.
	if src == null or dst == null or vw < 2 or vh < 2:
		return
	var sw := src.get_width()
	var sh := src.get_height()
	if sw < 2 or sh < 2:
		return
	var x0 := maxi(vx, 0)
	var y0 := maxi(vy, 0)
	var x1 := mini(vx + vw, dst.get_width())
	var y1 := mini(vy + vh, dst.get_height())
	if x1 <= x0 or y1 <= y0:
		return
	if absf(roll_deg) < 0.05:
		var blit_x := x0 - vx + overscan
		var blit_y := y0 - vy + overscan
		dst.blit_rect(src, Rect2i(blit_x, blit_y, x1 - x0, y1 - y0), Vector2i(x0, y0))
		return
	var rad := deg_to_rad(roll_deg)
	var c := cos(rad)
	var s := sin(rad)
	var cx := float(sw) * 0.5
	var cy := float(sh) * 0.5
	var max_x := sw - 1
	var y_limit := sh - 1
	for y in range(y0, y1):
		var dy := float((y - vy) + overscan) - cy
		for x in range(x0, x1):
			var dx := float((x - vx) + overscan) - cx
			var sx := cx + c * dx + s * dy
			var sy := cy - s * dx + c * dy
			var ix := clampi(roundi(sx), 0, max_x)
			var iy := clampi(roundi(sy), 0, y_limit)
			dst.set_pixel(x, y, src.get_pixel(ix, iy))


static func hill_slope(s_m: float) -> float:
	# Positive slope is a climb: the horizon rises as the road crests.
	var u := fposmod(s_m, ROUTE_CYCLE_M)
	return 0.018 * sin(u * 0.019) + 0.010 * sin(u * 0.041 + 0.7)


static func _route_curvature(spec: Dictionary, s_m: float) -> float:
	var segs = spec.get("route_segments", [])
	if segs is Array:
		var s := fposmod(s_m, ROUTE_CYCLE_M)
		for seg in segs:
			if not (seg is Dictionary) or not seg.has("k"):
				continue
			var row: Dictionary = seg
			var s0 := float(row.get("s0", 0.0))
			var s1 := float(row.get("s1", ROUTE_CYCLE_M))
			if s >= s0 and s < s1:
				return float(row["k"])
	return sin(s_m * 0.0085) * 0.0028 + 0.0012 * sin(s_m * 0.017 + 0.7)


static func _keyframes_value(keys, frame_index: int, fallback: float) -> float:
	if not (keys is Array) or keys.is_empty():
		return fallback
	var before_f := -100000
	var before_v := fallback
	var after_f := 100000
	var after_v := fallback
	var have_before := false
	var have_after := false
	for item in keys:
		var f := 0
		var v := fallback
		if item is Array and item.size() >= 2:
			f = int(item[0])
			v = float(item[1])
		elif item is Dictionary:
			f = int(item.get("frame", 0))
			v = float(item.get("deg", item.get("value", fallback)))
		else:
			continue
		if f <= frame_index and f >= before_f:
			before_f = f
			before_v = v
			have_before = true
		if f >= frame_index and f <= after_f:
			after_f = f
			after_v = v
			have_after = true
	if have_before and have_after and after_f > before_f:
		var u := float(frame_index - before_f) / float(after_f - before_f)
		return lerpf(before_v, after_v, _smoothstep(u))
	if have_before:
		return before_v
	if have_after:
		return after_v
	return fallback


static func _demo_head_yaw(frame_index: int) -> float:
	# Smooth look-left, back through center, then look-right, over 180 frames.
	var cyc := fposmod(float(frame_index), 180.0)
	if cyc < 45.0:
		return lerpf(0.0, -HEAD_YAW_LIMIT, _smoothstep(cyc / 45.0))
	if cyc < 90.0:
		return lerpf(-HEAD_YAW_LIMIT, 0.0, _smoothstep((cyc - 45.0) / 45.0))
	if cyc < 135.0:
		return lerpf(0.0, HEAD_YAW_LIMIT, _smoothstep((cyc - 90.0) / 45.0))
	return lerpf(HEAD_YAW_LIMIT, 0.0, _smoothstep((cyc - 135.0) / 45.0))


static func _head_pose(spec: Dictionary, frame_index: int) -> Vector2:
	var yaw := 0.0
	var pitch := 0.0
	if bool(spec.get("head_turn_demo", false)):
		yaw = _demo_head_yaw(frame_index)
		pitch = sin(float(frame_index) * 0.05) * 3.5
	if spec.has("head_yaw_deg"):
		yaw = float(spec.get("head_yaw_deg", 0.0))
	if spec.has("head_pitch_deg"):
		pitch = float(spec.get("head_pitch_deg", 0.0))
	var yk = spec.get("head_yaw_keyframes", [])
	if yk is Array and yk.size() > 0:
		yaw = _keyframes_value(yk, frame_index, yaw)
	var pk = spec.get("head_pitch_keyframes", [])
	if pk is Array and pk.size() > 0:
		pitch = _keyframes_value(pk, frame_index, pitch)
	return Vector2(
		clampf(yaw, -HEAD_YAW_LIMIT, HEAD_YAW_LIMIT),
		clampf(pitch, -HEAD_PITCH_LIMIT, HEAD_PITCH_LIMIT)
	)


static func _eye_parallax(yaw_deg: float, pitch_deg: float, focal_px: float) -> Dictionary:
	var yaw_t := tan(deg_to_rad(clampf(yaw_deg, -HEAD_YAW_LIMIT, HEAD_YAW_LIMIT)))
	var pitch_t := tan(deg_to_rad(clampf(pitch_deg, -HEAD_PITCH_LIMIT, HEAD_PITCH_LIMIT)))
	return {
		"far_dx": -yaw_t * focal_px * PARALLAX_FAR,
		"road_dx": -yaw_t * focal_px * PARALLAX_ROAD,
		"cabin_dx": -yaw_t * PARALLAX_CABIN,
		"column_dx": -yaw_t * PARALLAX_COLUMN,
		"horizon_dy": pitch_t * focal_px * 0.42,
		"cabin_dy": pitch_t * 3.2,
		"column_dy": pitch_t * 2.0,
	}


static func _profile_speed_units(profile: Array, frame: int, fallback: float) -> float:
	var prev_f := -100000
	var prev_s := fallback
	var next_f := 100000
	var next_s := fallback
	var have_prev := false
	var have_next := false
	for item in profile:
		if not (item is Dictionary):
			continue
		var row: Dictionary = item
		var f := int(row.get("frame", 0))
		var spd := float(row.get("speed", fallback))
		if f <= frame and f >= prev_f:
			prev_f = f
			prev_s = spd
			have_prev = true
		if f >= frame and f <= next_f:
			next_f = f
			next_s = spd
			have_next = true
	if have_prev and have_next and next_f > prev_f:
		var u := float(frame - prev_f) / float(next_f - prev_f)
		return lerpf(prev_s, next_s, u)
	if have_prev:
		return prev_s
	if have_next:
		return next_s
	return fallback


static func _profile_phase(profile: Array, frame: int) -> String:
	var phase := ""
	for item in profile:
		if not (item is Dictionary):
			continue
		var row: Dictionary = item
		if int(row.get("frame", 0)) <= frame and row.has("phase"):
			phase = str(row.get("phase", ""))
	if phase == "brake" or phase == "accel" or phase == "cruise":
		return phase
	return ""


static func _motion_state(spec: Dictionary, frame_index: int) -> Dictionary:
	# s_start_m plus the integrated speed_profile is the shared mileage s_m.
	var speed_units := float(spec.get("speed", 8.5))
	var s0 := float(spec.get("s_start_m", 0.0))
	var profile = spec.get("speed_profile", [])
	if profile is Array and profile.size() > 0:
		var s := s0
		var units := speed_units
		for f in range(frame_index):
			units = _profile_speed_units(profile, f, speed_units)
			s += units * 3.4 / 24.0
		units = _profile_speed_units(profile, frame_index, speed_units)
		var phase := _profile_phase(profile, frame_index)
		if phase == "":
			var earlier := _profile_speed_units(profile, maxi(0, frame_index - 8), speed_units)
			if units < earlier - 0.2:
				phase = "brake"
			elif units > earlier + 0.2:
				phase = "accel"
			else:
				phase = "cruise"
		return {"s_m": s, "speed": units, "speed_mps": units * 3.4, "phase": phase}
	var speed_mps := speed_units * 3.4
	return {
		"s_m": s0 + float(frame_index) / 24.0 * speed_mps,
		"speed": speed_units,
		"speed_mps": speed_mps,
		"phase": "cruise",
	}


static func _suspension_dy(s_m: float, phase: String) -> float:
	# Brake nose-dive pushes the cabin down. Acceleration squat lifts the nose.
	var pose := 0.0
	if phase == "brake":
		pose = 4.2
	elif phase == "accel":
		pose = -2.4
	var ripple := sin(s_m * 1.85) * 0.45 + sin(s_m * 4.4) * 0.15
	var bump_u := fposmod(s_m, 41.0)
	if bump_u < 2.0:
		var env := 1.0 - bump_u / 2.0
		ripple += env * env * 2.2
	return pose + ripple


static func _smooth_steer_return(frame_index: int, k: float, _lane_steer: float) -> float:
	var steer := 0.0
	var start := maxi(0, frame_index - 16)
	for f in range(start, frame_index + 1):
		var lane_f := _lane_state(f)
		var target := clampf(k * 1800.0 + float(lane_f["steer"]) * 12.0, -10.0, 10.0)
		steer = lerpf(steer, target, 0.34)
	return steer


static func _lagged_cam_x(frame_index: int) -> float:
	var start := maxi(0, frame_index - 14)
	var cam := float(_lane_state(start)["veh_x_m"])
	for f in range(start, frame_index + 1):
		cam = lerpf(cam, float(_lane_state(f)["veh_x_m"]), 0.2)
	return cam


static func _paint_speed_wind(im: Image, vx: int, vy: int, vw: int, vh: int, frame_index: int, speed_mps: float, vp_x: float, horizon: int) -> void:
	# Streaks radiate away from the vanishing point so they read as wind, not rain.
	var n := clampi(roundi(speed_mps * 0.34), 8, 18)
	var length := clampi(roundi(speed_mps * 0.42), 10, 26)
	var span := maxi(8, vh - (horizon - vy) - 12)
	for i in range(n):
		var rx := vx + 8 + posmod(i * 61 + frame_index * 13, maxi(8, vw - 16))
		var ry := horizon + 6 + posmod(i * 29 + frame_index * 9, span)
		var dx := float(rx) - vp_x
		var dy := float(ry - horizon)
		var mag := maxf(4.0, sqrt(dx * dx + dy * dy))
		var ex := rx + roundi(dx / mag * float(length))
		var ey := ry + roundi(dy / mag * float(length))
		var col := Color8(226, 234, 242, 255) if i % 2 == 0 else Color8(168, 184, 198, 255)
		_line(im, rx, ry, ex, ey, col)


static func _tint_glass(im: Image, x: int, y: int, w: int, h: int, desert: bool) -> void:
	var tr := 0.55 if desert else 0.42
	var tg := 0.68 if desert else 0.62
	var tb := 0.78 if desert else 0.78
	var amount := 0.18
	for yy in range(y, y + h):
		for xx in range(x, x + w):
			if xx < 0 or yy < 0 or xx >= im.get_width() or yy >= im.get_height():
				continue
			var p := im.get_pixel(xx, yy)
			im.set_pixel(xx, yy, Color(lerpf(p.r, tr, amount), lerpf(p.g, tg, amount), lerpf(p.b, tb, amount), 1.0))


static func _specular_streak(im: Image, x: int, y: int, w: int, h: int) -> void:
	var col := Color8(236, 246, 255, 255)
	var x0 := x + maxi(0, w / 8)
	var y0 := y
	var x1 := x + mini(w - 1, maxi(1, w / 2))
	var y1 := y + mini(h - 1, maxi(1, h / 3))
	_line(im, x0, y0, x1, y1, col)


static func _chase_pose(spec: Dictionary, frame_index: int) -> Dictionary:
	# One pose for the mirror and the exterior. behind_m is how far the moto
	# sits behind the SUV; both views read this same number.
	var chase = spec.get("chase", {})
	if not (chase is Dictionary) or chase.is_empty():
		return {"active": false, "behind_m": 18.0, "x_m": LANE_INNER_M, "kind": "moto"}
	var behind := float(chase.get("behind_m", 18.0))
	var keys = chase.get("behind_keyframes", [])
	if keys is Array and not keys.is_empty():
		behind = _keyframes_value(keys, frame_index, behind)
	return {
		"active": true,
		"behind_m": clampf(behind, 3.2, 80.0),
		"x_m": float(chase.get("x_m", LANE_INNER_M)),
		"kind": str(chase.get("kind", "moto")),
	}


static func _block_stroke(pixel_h: int) -> int:
	return clampi(pixel_h / 11, 1, 3)


static func _paint_block_moto(im: Image, cx: int, ground_y: int, pixel_h: int, _clip_bottom: int) -> void:
	# Rider and bike share one height. The rear tire's bottom row is ground_y.
	var h := maxi(5, pixel_h)
	var stroke := _block_stroke(h)
	var wheel_r := maxi(2, h / 5)
	var body_w := maxi(10, (h * 3) / 5)
	var top := ground_y - h
	var tire_c := Color8(12, 12, 14, 255)
	var suit := Color8(78, 108, 132, 255)
	var suit_hi := Color8(186, 206, 214, 255)
	var helm := Color8(236, 240, 244, 255)
	var tail := Color8(220, 36, 28, 255)
	var bike := Color8(36, 40, 48, 255)
	var rear_x := cx - body_w / 3
	var front_x := cx + body_w / 3
	_rect(im, rear_x - wheel_r - 1, ground_y - wheel_r * 2 - 1, wheel_r * 2 + 2, wheel_r * 2 + 2, Color8(8, 8, 10, 255))
	_rect(im, front_x - wheel_r - 1, ground_y - wheel_r * 2 - 1, wheel_r * 2 + 2, wheel_r * 2 + 2, Color8(8, 8, 10, 255))
	_rect(im, rear_x - wheel_r, ground_y - wheel_r * 2, wheel_r * 2, wheel_r * 2, tire_c)
	_rect(im, front_x - wheel_r, ground_y - wheel_r * 2, wheel_r * 2, wheel_r * 2, tire_c)
	if wheel_r >= 3:
		_rect(im, rear_x - stroke, ground_y - wheel_r - stroke, stroke * 2, stroke * 2, Color8(28, 28, 32, 255))
		_rect(im, front_x - stroke, ground_y - wheel_r - stroke, stroke * 2, stroke * 2, Color8(28, 28, 32, 255))
	var deck_y := ground_y - wheel_r - stroke
	_rect(im, rear_x, deck_y - stroke, maxi(stroke, front_x - rear_x), stroke + 1, bike)
	var torso_w := maxi(stroke * 2, (body_w * 3) / 5)
	var torso_h := maxi(stroke * 2, h / 3)
	var torso_top := top + maxi(stroke * 2, h / 5)
	_rect(im, cx - torso_w / 2, torso_top, torso_w, torso_h, suit)
	if h >= 14:
		_rect(im, cx - torso_w / 2, torso_top, maxi(1, torso_w / 3), torso_h, suit_hi)
	var helm_w := maxi(stroke * 2, (torso_w * 3) / 4)
	var helm_h := maxi(stroke * 2, h / 5)
	_rect(im, cx - helm_w / 2 - 1, top - 1, helm_w + 2, helm_h + 2, Color8(16, 18, 22, 255))
	_rect(im, cx - helm_w / 2, top, helm_w, helm_h, helm)
	if h >= 12:
		_rect(im, cx - maxi(1, helm_w / 4), top + helm_h / 3, maxi(1, helm_w / 2), maxi(1, helm_h / 3), Color8(36, 64, 84, 255))
	_rect(im, rear_x - stroke, deck_y - stroke * 2, stroke + 1, stroke + 1, tail)


static func _paint_block_suv(im: Image, cx: int, ground_y: int, pixel_w: int, _clip_bottom: int) -> void:
	var w := maxi(6, pixel_w)
	var h := maxi(5, (w * 3) / 4)
	var body := Color8(186, 142, 86, 255)
	var body_hi := Color8(214, 176, 118, 255)
	var glass := Color8(64, 86, 102, 255)
	var tail := Color8(176, 28, 24, 255)
	var tire := Color8(16, 16, 18, 255)
	var spare := Color8(52, 52, 56, 255)
	var top := ground_y - h
	var wheel_h := maxi(2, h / 5)
	_rect(im, cx - w / 2, top, w, h - wheel_h, body)
	_rect(im, cx - w / 2, top, w, maxi(1, h / 8), body_hi)
	var cab_w := maxi(3, (w * 2) / 3)
	_rect(im, cx - cab_w / 2, top + maxi(1, h / 8), cab_w, maxi(2, h / 4), glass)
	_rect(im, cx - w / 2, ground_y - wheel_h, maxi(2, w / 6), wheel_h, tire)
	_rect(im, cx + w / 2 - maxi(2, w / 6), ground_y - wheel_h, maxi(2, w / 6), wheel_h, tire)
	var spare_r := maxi(2, w / 7)
	_rect(im, cx - spare_r, top + h / 3, spare_r * 2, spare_r * 2, spare)
	if w >= 10:
		_rect(im, cx - w / 2 + 1, top + h / 2, maxi(2, w / 8), maxi(2, h / 8), tail)
		_rect(im, cx + w / 2 - maxi(3, w / 8) - 1, top + h / 2, maxi(2, w / 8), maxi(2, h / 8), tail)


static func _paint_mirror_moto(im: Image, cx: int, ground_y: int, pixel_h: int) -> void:
	# Rear view in the glass: helmet, rider, red tail facing the driver, one tire on the road.
	var h := maxi(12, pixel_h)
	var helm_h := maxi(4, h * 4 / 16)
	var torso_h := maxi(4, h * 5 / 16)
	var tail_h := maxi(3, h * 3 / 16)
	var wheel_h := h - helm_h - torso_h - tail_h
	if wheel_h < 3:
		wheel_h = 3
		h = helm_h + torso_h + tail_h + wheel_h
	var top := ground_y - h
	var wheel_w := maxi(6, h * 5 / 12)
	var body_w := maxi(5, wheel_w - 2)
	var helm_w := maxi(4, body_w - 1)
	var ink := Color8(12, 14, 18, 255)
	_rect(im, cx - wheel_w / 2 - 1, ground_y - wheel_h - 1, wheel_w + 2, wheel_h + 1, ink)
	_rect(im, cx - wheel_w / 2, ground_y - wheel_h, wheel_w, wheel_h, Color8(16, 16, 18, 255))
	_rect(im, cx - 1, ground_y - wheel_h + 1, 2, maxi(1, wheel_h - 2), Color8(70, 74, 80, 255))
	var tail_y := ground_y - wheel_h - tail_h
	_rect(im, cx - body_w / 2 - 1, tail_y - 1, body_w + 2, tail_h + 2, ink)
	_rect(im, cx - body_w / 2, tail_y, body_w, tail_h, Color8(36, 40, 48, 255))
	_rect(im, cx - 2, tail_y, 4, maxi(2, tail_h - 1), Color8(220, 36, 28, 255))
	var torso_y := top + helm_h
	_rect(im, cx - body_w / 2 - 1, torso_y - 1, body_w + 2, torso_h + 2, ink)
	_rect(im, cx - body_w / 2, torso_y, body_w, torso_h, Color8(78, 108, 132, 255))
	_rect(im, cx - body_w / 2, torso_y, maxi(1, body_w / 3), torso_h, Color8(186, 206, 214, 255))
	_rect(im, cx - helm_w / 2 - 1, top - 1, helm_w + 2, helm_h + 2, ink)
	_rect(im, cx - helm_w / 2, top, helm_w, helm_h, Color8(236, 240, 244, 255))
	_rect(im, cx - helm_w / 4, top + helm_h / 2, maxi(2, helm_w / 2), maxi(1, helm_h / 3), Color8(36, 64, 84, 255))


static func _paint_mirror_chase(plate: Image, ix: int, iy: int, iw: int, ih: int, horizon_m: int, vp: float, focal: float, cam_x: float, k_back: float, view: Dictionary) -> void:
	var behind := maxf(3.2, float(view.get("behind_m", 18.0)))
	var x_m := float(view.get("chase_x_m", LANE_INNER_M))
	var cx := roundi(_screen_x(vp, x_m, cam_x, k_back, behind, focal))
	cx = clampi(cx, ix + 6, ix + iw - 7)
	# Closer bikes sit lower and larger, so the approach still reads in the glass.
	var gy := horizon_m + roundi(focal * 1.15 / behind)
	var pixel_h := maxi(12, roundi(1.35 * focal / behind))
	if pixel_h > ih - 4:
		pixel_h = ih - 4
	if gy > iy + ih - 2:
		gy = iy + ih - 2
	if gy - pixel_h < iy + 1:
		gy = iy + 1 + pixel_h
	_paint_mirror_moto(plate, cx, gy, pixel_h)


static func _paint_suv_chase_pair(im: Image, max_y: int, horizon: int, vp_x: float, focal_px: float, cam_h: float, k: float, pose: Dictionary, vehicle_pack: Dictionary) -> void:
	var behind := float(pose.get("behind_m", 12.0))
	var x_m := float(pose.get("x_m", LANE_INNER_M))
	# Camera sits one lane left of the pair so the near moto does not cover the SUV.
	# The SUV is cam_gap plus the same behind_m the mirror used.
	var cam_gap := 3.2
	var cam_x := x_m - 3.4
	var suv_d := cam_gap + behind
	var moto_d := cam_gap
	var suv_y := mini(_y_of_d(horizon, focal_px, cam_h, suv_d), max_y - 2)
	var moto_y := mini(_y_of_d(horizon, focal_px, cam_h, moto_d), max_y - 2)
	var suv_x := roundi(_screen_x(vp_x, x_m, cam_x, k, suv_d, focal_px))
	# Keep the pursuer beside the SUV, not stacked on its rear glass.
	var moto_x := roundi(_screen_x(vp_x, x_m - 2.2, cam_x, k, moto_d, focal_px))
	var suv_w := maxi(4, roundi(1.90 * focal_px / suv_d))
	var rear := _pack_image(vehicle_pack, "rear")
	if rear != null and not rear.is_empty() and suv_w >= 10:
		var aspect := float(rear.get_height()) / float(maxi(1, rear.get_width()))
		var suv_h := maxi(4, roundi(float(suv_w) * aspect))
		_draw_traffic_car(im, suv_x, suv_y, suv_w, suv_h, rear, false, max_y)
	else:
		_paint_block_suv(im, suv_x, suv_y, suv_w, max_y)
	var moto_h := maxi(6, roundi(1.35 * focal_px / moto_d))
	_paint_block_moto(im, moto_x, moto_y, moto_h, max_y)


static func _paint_mirror_plate(im: Image, x: int, y: int, w: int, h: int, bias: float, view: Dictionary) -> void:
	# The road behind, painted by the same painters as the road ahead at three times the size of
	# the glass and brought down into it: the mirror shows the world the windshield shows, going
	# away. With "glass_keyed" the cockpit plate has the glass cut out of it and is drawn over
	# this, so the view takes the shape of the mirror; otherwise it gets a bezel of its own.
	var scale := 3
	var ww := w * scale
	var wh := h * scale
	var world := Image.create_empty(ww, wh, false, Image.FORMAT_RGBA8)
	var desert := bool(view.get("desert", false))
	world.fill(Color8(186, 118, 72, 255) if desert else Color8(15, 22, 38, 255))
	var k := float(view.get("k", 0.0))
	var k_back := -k
	var centre := str(view.get("mirror_key", "")) == "rearview_mirror_rect"
	# The rear window is short, so the centre mirror is a long lens: a bike behind the bumper
	# stays a shape you can point at. The side mirrors see wider.
	var focal := maxf(16.0, float(maxi(w, h)) * (2.8 if centre else 1.45)) * float(scale)
	var horizon := roundi(float(wh) * (0.38 if centre else 0.34))
	var vp := float(ww) * (0.5 + bias)
	var cam_h := 1.15
	var cam_x := float(view.get("cam_x_m", LANE_OUTER_M))
	var s_ego := float(view.get("s_ego", 0.0))
	var flow := float(view.get("flow", 1.0))
	_paint_sky(world, 0, 0, ww, horizon, k_back, desert, 0)
	_paint_road(world, 0, ww, wh, horizon, vp, cam_x, cam_h, focal, k_back, -s_ego, desert, flow)
	_paint_guardrails(world, 0, ww, wh, horizon, vp, cam_x, focal, cam_h, k_back, -s_ego, desert)
	_paint_poles(world, 0, ww, wh, horizon, vp, cam_x, focal, cam_h, k_back, -s_ego, desert)
	var traffic: Dictionary = {}
	var raw_t = view.get("traffic", {})
	if raw_t is Dictionary:
		traffic = raw_t
	# A scripted chase replaces the generic "something behind" sprites so the mirror shows that
	# one motorcycle, in the lane and at the distance the exterior shot uses.
	if bool(view.get("chase_active", false)):
		_paint_mirror_chase(world, 0, 0, ww, wh, horizon, vp, focal, cam_x, k_back, view)
	elif bool(view.get("traffic_on", true)):
		var cars: Array = _collect_traffic(float(view.get("cyc", 0.0)), s_ego, desert, traffic)
		for car in cars:
			var dcar := float(car.get("d", 0.0))
			if dcar > -1.0 or dcar < -70.0:
				continue
			var d_car := -dcar
			var cx := roundi(_screen_x(vp, float(car.get("x", LANE_OUTER_M)), cam_x, k_back, d_car, focal))
			var cy := mini(horizon + roundi(focal * cam_h / maxf(d_car, 0.4)), wh - 1)
			var tw := mini(ww, maxi(2, roundi(float(car.get("w", 1.8)) * focal / maxf(d_car, 0.4))))
			var spr: Image = car.get("spr", null)
			var th := maxi(2, roundi(float(tw) * 0.62))
			if spr != null and not spr.is_empty() and spr.get_width() > 0:
				th = maxi(2, roundi(float(tw) * float(spr.get_height()) / float(maxi(1, spr.get_width()))))
			_draw_traffic_car(world, cx, cy, tw, mini(th, wh), spr, false, wh)
	var plate := Image.create_empty(w, h, false, Image.FORMAT_RGBA8)
	var cells := float(scale * scale)
	for py in h:
		for px in w:
			var red := 0.0
			var green := 0.0
			var blue := 0.0
			for sy in scale:
				for sx in scale:
					var c := world.get_pixel(px * scale + sx, py * scale + sy)
					red += c.r
					green += c.g
					blue += c.b
			plate.set_pixel(px, py, Color(red / cells, green / cells, blue / cells, 1.0))
	_tint_glass(plate, 0, 0, w, h, desert)
	_specular_streak(plate, 0, 0, w, h)
	if not bool(view.get("glass_keyed", false)):
		var bezel := Color8(10, 12, 16, 255)
		_rect(plate, 0, 0, w, 1, bezel)
		_rect(plate, 0, h - 1, w, 1, bezel)
		_rect(plate, 0, 0, 1, h, bezel)
		_rect(plate, w - 1, 0, 1, h, bezel)
	var dest_x := x
	var dest_y := y
	var sx0 := 0
	var sy0 := 0
	var bw := w
	var bh := h
	if dest_x < 0:
		sx0 -= dest_x
		bw += dest_x
		dest_x = 0
	if dest_y < 0:
		sy0 -= dest_y
		bh += dest_y
		dest_y = 0
	if bw < 1 or bh < 1 or dest_x >= im.get_width() or dest_y >= im.get_height():
		return
	bw = mini(bw, im.get_width() - dest_x)
	bh = mini(bh, im.get_height() - dest_y)
	if bw < 1 or bh < 1:
		return
	im.blit_rect(plate, Rect2i(sx0, sy0, bw, bh), Vector2i(dest_x, dest_y))


static func _paint_live_mirrors(im: Image, vehicle_pack: Dictionary, origin_x: int, origin_y: int, view: Dictionary) -> void:
	for key in ["rearview_mirror_rect", "left_mirror_rect", "right_mirror_rect"]:
		var rect = vehicle_pack.get(key, [])
		if not (rect is Array) or rect.size() < 4:
			continue
		var rw := int(rect[2])
		var rh := int(rect[3])
		if rw < 3 or rh < 3:
			continue
		var bias := 0.0
		if str(key) == "left_mirror_rect":
			bias = -0.28
		elif str(key) == "right_mirror_rect":
			bias = 0.28
		view["mirror_key"] = str(key)
		view["glass_keyed"] = bool(vehicle_pack.get("mirror_glass_keyed", false))
		_paint_mirror_plate(im, origin_x + int(rect[0]), origin_y + int(rect[1]), rw, rh, bias, view)


static func _paint_portrait_photo(im: Image, cockpit_img: Image, vehicle_pack: Dictionary, mode: String, vx: int, vy: int, vw: int, vh: int, frame_index: int, signal_dir: int, steer_deg: float, rpm_norm: float, speed_norm: float, kmh: int, lean_dx: int, vib: int, view: Dictionary) -> void:
	# Clip the landscape cockpit into the portrait window. Wheel, hands, and dials
	# are painted in cockpit space first so the crop cannot skip the HUD.
	var cw := maxi(1, cockpit_img.get_width())
	var ch := maxi(1, cockpit_img.get_height())
	var plate := Image.create_empty(cw, ch, false, Image.FORMAT_RGBA8)
	var cdx := int(view.get("cabin_dx", 0))
	var cdy := int(view.get("cabin_dy", 0))
	var colx := int(view.get("column_dx", cdx))
	var coly := int(view.get("column_dy", cdy))
	var keyed := bool(vehicle_pack.get("mirror_glass_keyed", false))
	if keyed and view.has("k"):
		_paint_live_mirrors(plate, vehicle_pack, cdx, cdy, view)
	_blend_clipped(plate, cockpit_img, Rect2i(0, 0, cw, ch), Vector2i(cdx, cdy))
	if not keyed and view.has("k"):
		_paint_live_mirrors(plate, vehicle_pack, cdx, cdy, view)
	_paint_photo_hud(plate, vehicle_pack, mode, colx, coly, frame_index, signal_dir, steer_deg, rpm_norm, speed_norm, kmh, 0, 0)
	var src_w := mini(cw, vw)
	var src_h := mini(ch, vh)
	var focus_x := int(cw / 2)
	var wpos = vehicle_pack.get("hands_pos", vehicle_pack.get("wheel_pos", [86, 140]))
	if wpos is Array and wpos.size() >= 1:
		focus_x = int(wpos[0])
	var src_x := clampi(focus_x - int(src_w / 2), 0, maxi(0, cw - src_w))
	var src_y := maxi(0, ch - src_h)
	var dx := vx + int((vw - src_w) / 2) + lean_dx
	var dy := vy + (vh - src_h) + vib
	_blend_clipped(im, plate, Rect2i(src_x, src_y, src_w, src_h), Vector2i(dx, dy))


static func _paint_fallback_cockpit(im: Image, vx: int, vw: int, max_y: int, dash_screen: int, frame_index: int, signal_dir: int, steer_deg: float, rpm_norm: float, speed_norm: float, portrait: bool) -> void:
	var vib := 1 if (frame_index % 4 == 0) else 0
	_rect(im, vx, dash_screen + vib, vw, max_y - (dash_screen + vib), Color8(20, 26, 36, 255))
	_rect(im, vx, dash_screen + vib, vw, 4, Color8(62, 78, 92, 255))
	var f_wc := vx + (64 if portrait else 96)
	var f_wy := max_y - (24 if portrait else 20) + vib
	_draw_gauge_needle(im, f_wc - 14, dash_screen + 18 + vib, 8, rpm_norm, Color8(255, 112, 72, 255), 140.0, 400.0, null, 0, 0)
	_draw_gauge_needle(im, f_wc + 14, dash_screen + 18 + vib, 8, speed_norm, Color8(236, 248, 255, 255), 140.0, 400.0, null, 0, 0)
	_draw_turn_signal(im, f_wc, dash_screen + 8 + vib, signal_dir, frame_index)
	_draw_wheel_and_hands(im, f_wc, f_wy, max_y, clampf(steer_deg / 14.0, -0.75, 0.75))


static func paint(
	im: Image,
	spec: Dictionary,
	frame_index: int,
	aspect: String,
	vehicle_pack: Dictionary = {},
	traffic_pack: Dictionary = {}
) -> void:
	if im == null:
		return
	_keeps_lane = not bool(spec.get("lane_change", true))
	var portrait := aspect == "portrait"
	var vx := 70 if portrait else 0
	var vy := 0 if portrait else 120
	var vw := 180 if portrait else 320
	var vh := 320 if portrait else 180
	var max_y := vy + vh

	var mode := str(spec.get("mode", vehicle_pack.get("mode", "car_fpv")))
	var desert := str(spec.get("road_env", "urban_night")) == "desert_day"
	var motion := _motion_state(spec, frame_index)
	var speed_mps := float(motion["speed_mps"])
	var s_ego := float(motion["s_m"])
	var phase := str(motion["phase"])
	var k := _route_curvature(spec, s_ego)

	var lane := _lane_state(frame_index)
	var veh_x_m := float(lane["veh_x_m"])
	if spec.has("lateral_keys"):
		veh_x_m = _keyframes_value(spec.lateral_keys, frame_index, veh_x_m)
	var lane_steer := float(lane["steer"])
	var signal_dir := int(lane["signal"])
	var cyc := float(lane["cyc"])

	var cockpit_img := _pack_image(vehicle_pack, "cockpit")
	var has_photo := cockpit_img != null and not cockpit_img.is_empty()
	var vp_arr: Array = vehicle_pack.get("vp", [160, 68])
	if vp_arr.size() < 2:
		vp_arr = [160, 68]
	var vp_scale := float(vw) / 320.0 if portrait else 1.0
	var vp_x := float(vx) + float(vp_arr[0]) * vp_scale
	var horizon := clampi(vy + int(vehicle_pack.get("horizon_y", vp_arr[1])), vy + 24, vy + vh - 40)
	var focal_px := maxf(24.0, float(vehicle_pack.get("focal_px", 160.0)))
	if portrait:
		focal_px *= 0.65
	var cam_default := 1.25
	if mode == "moto_chase":
		cam_default = 1.05
	elif mode == "moto_fpv":
		cam_default = 1.3
	var cam_h := maxf(0.4, float(vehicle_pack.get("camera_height_m", cam_default)))
	var driver_offset_m := 0.0
	var proj_cam_h := cam_h
	var proj_focal := focal_px
	if mode == "car_fpv":
		driver_offset_m = float(vehicle_pack.get("driver_offset_m", -0.4))
		if has_photo:
			# Cockpit photo is centered on the tunnel at vp_x. Eye height is the
			# seated spec on the vehicle (SUV 1.22 m), not a shortened stand-in.
			driver_offset_m = 0.0
			proj_cam_h = cam_h
			proj_focal = maxf(220.0, focal_px)
	elif mode == "moto_chase" or mode == "suv_chase":
		proj_cam_h = 1.05
		proj_focal = 235.0
	else:
		driver_offset_m = float(vehicle_pack.get("driver_offset_m", 0.0))
	var cam_x_m := _lagged_cam_x(frame_index) if mode == "moto_chase" else veh_x_m + driver_offset_m
	if mode == "suv_chase":
		var pose_cam := _chase_pose(spec, frame_index)
		if bool(pose_cam["active"]):
			cam_x_m = float(pose_cam["x_m"]) - 3.4

	var steer_deg := _smooth_steer_return(frame_index, k, lane_steer)
	if spec.has("steering_keys"):
		steer_deg = _keyframes_value(spec.steering_keys, frame_index, steer_deg)
	var lean_deg := clampf((-k * 2200.0) + lane_steer * 11.0, -10.0, 10.0)
	if mode == "moto_chase" or mode == "moto_fpv":
		# Positive k (road curves right) and positive lane_steer (move right) lean clockwise.
		lean_deg = clampf(k * 2800.0 + lane_steer * 18.0, -22.0, 22.0)
	var cam_roll_deg := 0.0
	if mode == "moto_chase":
		cam_roll_deg = -lean_deg * 0.35
	elif mode == "moto_fpv":
		cam_roll_deg = -lean_deg * 0.55

	var pose := _head_pose(spec, frame_index)
	var shifts := _eye_parallax(float(pose.x), float(pose.y), focal_px)
	var far_dx := float(shifts["far_dx"])
	var road_dx := float(shifts["road_dx"])
	var hill_dy := roundi(hill_slope(s_ego) * -420.0)
	var pitch_dy := roundi(float(shifts["horizon_dy"]))
	var dash_cap := vy + int(vehicle_pack.get("dash_y", 126)) - 10
	# Brake pitches the view down onto the road after the driver looks forward again.
	var brake_lift := 4 if phase == "brake" else 0
	horizon = clampi(horizon + hill_dy + pitch_dy - brake_lift, vy + 18, mini(vy + vh - 32, dash_cap))
	var road_flow := 1.0
	if mode == "moto_chase":
		road_flow = 1.85 + clampf(speed_mps / 20.0, 0.0, 1.6)
	elif mode == "moto_fpv":
		road_flow = 1.35 + clampf(speed_mps / 34.0, 0.0, 0.7)

	var overscan := 36
	var roll_world := mode == "moto_chase" or mode == "moto_fpv"
	var world := im
	var wvx := vx
	var wvy := vy
	var wvw := vw
	var whorizon := horizon
	var wvp_x := vp_x
	var wmax_y := max_y
	if roll_world:
		world = Image.create_empty(vw + overscan * 2, vh + overscan * 2, false, Image.FORMAT_RGBA8)
		if desert:
			world.fill(Color8(186, 118, 72, 255))
		else:
			world.fill(Color8(15, 22, 38, 255))
		wvx = 0
		wvy = 0
		wvw = vw + overscan * 2
		whorizon = horizon - vy + overscan
		wvp_x = vp_x - float(vx) + float(overscan)
		wmax_y = vh + overscan * 2

	var road_vp := wvp_x + road_dx
	_paint_sky(world, wvx, wvy, wvw, whorizon, k, desert, roundi(far_dx))
	if whorizon + 1 < wmax_y:
		_paint_road(world, wvx, wvw, wmax_y, whorizon, road_vp, cam_x_m, proj_cam_h, proj_focal, k, s_ego, desert, road_flow)
	if spec.has("deck_break_m"):
		_paint_deck_break(world, whorizon, road_vp, cam_x_m, proj_focal, proj_cam_h, float(spec.deck_break_m)-s_ego)
	_paint_guardrails(world, wvx, wvw, wmax_y, whorizon, road_vp, cam_x_m, proj_focal, proj_cam_h, k, s_ego, desert)
	_paint_poles(world, wvx, wvw, wmax_y, whorizon, road_vp, cam_x_m, proj_focal, proj_cam_h, k, s_ego, desert)
	_paint_traffic(world, wmax_y, whorizon, road_vp, cam_x_m, proj_focal, proj_cam_h, k, s_ego, cyc, desert, traffic_pack, spec)
	_paint_lead_car(world, wmax_y, whorizon, road_vp, cam_x_m, proj_focal, proj_cam_h, k, spec, frame_index, traffic_pack)
	if roll_world:
		_blit_rolled_world(im, world, vx, vy, vw, vh, cam_roll_deg, overscan)

	if mode == "moto_chase":
		# Bike stays upright in screen space. The rear sheet is already leaned, and it
		# is drawn after the horizon roll so the lean reads against the tilted road.
		_paint_chase_bike(im, max_y, horizon, vp_x + road_dx, veh_x_m, cam_x_m, proj_focal, proj_cam_h, k, lean_deg, vehicle_pack, speed_mps, frame_index)
		_paint_speed_wind(im, vx, vy, vw, vh, frame_index, speed_mps, vp_x + road_dx, horizon)
		return
	if mode == "suv_chase":
		# Exterior of the same chase the mirrors just showed: SUV ahead, moto behind it.
		_paint_suv_chase_pair(im, max_y, horizon, vp_x + road_dx, proj_focal, proj_cam_h, k, _chase_pose(spec, frame_index), vehicle_pack)
		return

	var dash_rel := int(vehicle_pack.get("dash_y", 126))
	var dash_screen := (max_y - 70) if portrait else (vy + dash_rel)
	if not desert:
		_paint_rain(im, vx, vy, vw, frame_index, dash_screen)
		if bool(vehicle_pack.get("has_wipers", mode == "car_fpv")):
			_paint_wipers(im, vehicle_pack, vx, vy, vw, frame_index, dash_screen, portrait)

	if not bool(spec.get("cockpit", true)):
		return

	var kmh := clampi(roundi(speed_mps * 3.6), 0, 299)
	var speed_norm := clampf(float(kmh) / 220.0, 0.06, 0.97)
	var in_gear := fposmod(float(kmh), 42.0)
	var rpm_norm := clampf(0.22 + in_gear / 42.0 * 0.68, 0.1, 0.96)
	if phase == "brake":
		rpm_norm = clampf(rpm_norm * 0.42, 0.06, 0.45)

	if has_photo:
		var cw := mini(vw, cockpit_img.get_width())
		var ch := mini(vh, cockpit_img.get_height())
		var vib := 1 if (frame_index % 4 == 0) else 0
		var lean_dx := 0
		if mode == "moto_fpv":
			# Handlebar counter-shift: the bars move opposite the lean and stay locked to the gauges.
			lean_dx = clampi(roundi(-lean_deg * 5.0 / 22.0), -6, 6)
		var split_cabin := mode == "car_fpv"
		var cab_dx := roundi(float(shifts["cabin_dx"])) if split_cabin else roundi(float(shifts["column_dx"]))
		var cab_dy := roundi(float(shifts["cabin_dy"])) if split_cabin else roundi(float(shifts["column_dy"]))
		var col_dx := roundi(float(shifts["column_dx"]))
		var col_dy := roundi(float(shifts["column_dy"]))
		var sus := roundi(_suspension_dy(s_ego, phase))
		if mode != "car_fpv":
			sus = roundi(float(sus) * 0.35)
		var cabin_x := vx + lean_dx + cab_dx
		var cabin_y := vy + vib + sus + cab_dy
		var column_x := vx + lean_dx + col_dx
		var column_y := vy + vib + sus + col_dy
		var chase_pose := _chase_pose(spec, frame_index)
		var mirror_view := {
			"k": k,
			"s_ego": s_ego,
			"cam_x_m": cam_x_m,
			"desert": desert,
			"cyc": cyc,
			"flow": road_flow,
			"traffic": traffic_pack,
			"traffic_on": bool(spec.get("traffic", true)),
			"cabin_dx": cab_dx,
			"cabin_dy": vib + sus + cab_dy,
			"column_dx": col_dx,
			"column_dy": vib + sus + col_dy,
			"chase_active": chase_pose["active"],
			"behind_m": chase_pose["behind_m"],
			"chase_x_m": chase_pose["x_m"],
		}
		if portrait:
			_paint_portrait_photo(im, cockpit_img, vehicle_pack, mode, vx, vy, vw, vh, frame_index, signal_dir, steer_deg, rpm_norm, speed_norm, kmh, lean_dx, vib, mirror_view)
		else:
			# A plate with the mirrors' glass cut out goes over the mirror views; any other under them.
			var keyed := bool(vehicle_pack.get("mirror_glass_keyed", false))
			if keyed:
				_paint_live_mirrors(im, vehicle_pack, cabin_x, cabin_y, mirror_view)
			_blend_clipped(im, cockpit_img, Rect2i(0, 0, cw, ch), Vector2i(cabin_x, cabin_y))
			if not keyed:
				_paint_live_mirrors(im, vehicle_pack, cabin_x, cabin_y, mirror_view)
			_paint_photo_hud(im, vehicle_pack, mode, column_x, column_y, frame_index, signal_dir, steer_deg, rpm_norm, speed_norm, kmh, 0, 0)
		return

	_paint_fallback_cockpit(im, vx, vw, max_y, dash_screen, frame_index, signal_dir, steer_deg, rpm_norm, speed_norm, portrait)


# The inner lanes have fallen away. The broken lip, rubble and striped marker
# share road coordinates with the cockpit so their parallax follows the swerve.
static func _paint_deck_break(im: Image, horizon: int, vp: float, eye: float, focal: float, height: float, d: float) -> void:
	if d < -19.0 or d > 180.0:
		return
	for dy in range(2, 82):
		var z := height * focal / float(dy)
		var run := z - d
		if run < -1.0 or run > 18.0:
			continue
		var px := focal / z
		var left := roundi(vp + (-7.0-eye)*px)
		var lip := 5.7 + 0.26*sin(run*3.0) + 0.12*sin(run*11.0)
		var right := roundi(vp + (lip-eye)*px)
		var y := horizon+dy
		var shade := Color8(33,24,36) if run < 13.0 else Color8(67,45,45)
		if run < 0.35:
			shade = Color8(161,110,81)
		_rect(im,left,y,right-left,1,shade)
		_rect(im,right,y,maxi(1,roundi(px*0.16)),1,Color8(220,158,106))
		for j in range(4):
			var slab := roundi(vp + (lip-eye-0.4-j*1.34+0.18*sin(run*2.0+j))*px)
			if run < 2.0+j or run > 14.0:
				_rect(im,slab,y,maxi(1,roundi(px*0.25)),1,Color8(100,70,61))
	if d < 2.5:
		return
	var scale := focal/d
	var bottom := horizon+roundi(height*scale)
	var mid := roundi(vp+(3.0-eye)*scale)
	var span := maxi(3,roundi(2.15*scale))
	var top := bottom-maxi(3,roundi(1.16*scale))
	var h := maxi(2,roundi(0.42*scale))
	for side in [-1,1]:
		var x := mid+roundi(side*span*0.8)
		_rect(im,x,top,maxi(1,roundi(0.11*scale)),bottom-top,Color8(60,43,40))
	_rect(im,mid-span-1,top-1,2*span+2,h+2,Color8(45,32,33))
	for xx in range(-span,span):
		for yy in range(h):
			var light := posmod(xx+yy,2*h)<h
			_rect(im,mid+xx,top+yy,1,1,Color8(248,217,157) if light else Color8(198,52,31))
