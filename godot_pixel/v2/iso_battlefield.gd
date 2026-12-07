extends RefCounted
## Red Alert-style 45-degree isometric bird's-eye strategic battlefield & city animator.
## Overlays moving armored convoys / troop columns, arcing artillery shells, explosions, and smoke plumes.

static func _rect(im: Image, x: int, y: int, w: int, h: int, color: Color) -> void:
	var box := Rect2i(x, y, w, h).intersection(Rect2i(0, 0, im.get_width(), im.get_height()))
	if box.has_area():
		im.fill_rect(box, color)


static func _plot(im: Image, x: int, y: int, color: Color) -> void:
	if x < 0 or y < 0 or x >= im.get_width() or y >= im.get_height():
		return
	im.set_pixel(x, y, color)


static func _draw_iso_unit(im: Image, cx: int, cy: int, kind: String, dir_x: int, frame_index: int) -> void:
	# Contact shadow
	_rect(im, cx - 5, cy, 11, 2, Color8(14, 16, 22, 180))
	if kind == "tank":
		# Isometric armored tank / APC
		_rect(im, cx - 5, cy - 5, 10, 5, Color8(54, 62, 72, 255))
		_rect(im, cx - 4, cy - 6, 8, 2, Color8(122, 134, 146, 255))
		_rect(im, cx - 2, cy - 8, 5, 3, Color8(88, 98, 112, 255))
		_rect(im, cx + (2 if dir_x >= 0 else -6), cy - 7, 4, 1, Color8(186, 198, 212, 255))
		_plot(im, cx, cy - 7, Color8(236, 72, 68, 255))
	elif kind == "boat":
		_rect(im, cx - 6, cy - 3, 12, 3, Color8(72, 52, 38, 255))
		_rect(im, cx - 2, cy - 6, 4, 3, Color8(186, 54, 48, 255))
		_plot(im, cx + (5 if dir_x < 0 else -5), cy - 1, Color8(212, 232, 246, 255))
	else:
		# Isometric Ming marching troop block (3 staggered banner/spear soldiers)
		var bob := 1 if (frame_index / 4) % 2 == 0 else 0
		for off in [[-3, 0], [0, -2], [3, 1]]:
			var ux := cx + int(off[0])
			var uy := cy + int(off[1]) - bob
			_rect(im, ux - 1, uy - 5, 3, 4, Color8(186, 56, 52, 255))
			_rect(im, ux - 1, uy - 7, 3, 2, Color8(196, 206, 218, 255))
			_plot(im, ux + (1 if dir_x >= 0 else -1), uy - 8, Color8(242, 212, 112, 255))


static func _route_sample(waypoints: Array, t_norm: float) -> Dictionary:
	if waypoints.size() < 2:
		var p0: Array = waypoints[0] if waypoints.size() == 1 else [0, 0]
		return {"x": roundi(float(p0[0])), "y": roundi(float(p0[1])), "dx": 1.0, "dy": 0.0}
	var seg_lens: Array[float] = []
	var total := 0.0
	for i in range(waypoints.size() - 1):
		var a: Array = waypoints[i]
		var b: Array = waypoints[i + 1]
		var dlen := Vector2(float(b[0]) - float(a[0]), float(b[1]) - float(a[1])).length()
		seg_lens.append(dlen)
		total += dlen
	var target := clampf(t_norm, 0.0, 0.9999) * maxf(1.0, total)
	var acc := 0.0
	for i in range(seg_lens.size()):
		var sl := seg_lens[i]
		if target <= acc + sl or i == seg_lens.size() - 1:
			var a: Array = waypoints[i]
			var b: Array = waypoints[i + 1]
			var u := clampf((target - acc) / maxf(0.001, sl), 0.0, 1.0)
			return {
				"x": roundi(lerpf(float(a[0]), float(b[0]), u)),
				"y": roundi(lerpf(float(a[1]), float(b[1]), u)),
				"dx": float(b[0]) - float(a[0]),
				"dy": float(b[1]) - float(a[1]),
			}
		acc += sl
	return {"x": 0, "y": 0, "dx": 1.0, "dy": 0.0}


static func _iso_dir_index(dx: float, dy: float, n_dirs: int = 4) -> int:
	# 0=NE, 1=SE, 2=SW, 3=NW. Six-direction sheets add 4=N and 5=S.
	if n_dirs >= 6 and absf(dx) < absf(dy) * 0.38:
		return 5 if dy >= 0.0 else 4
	if dx >= 0.0:
		return 0 if dy <= 0.0 else 1
	return 2 if dy >= 0.0 else 3


static func _ground_contact(im: Image, px: int, py: int, cw: int, ch: int, dx: float, dy: float, kind: String, frame_index: int, slot: int) -> void:
	var shadow_w := maxi(8, int(cw * 2 / 5.0))
	var foot_y := py + int(ch / 2.0) - 1
	_rect(im, px - int(shadow_w / 2.0), foot_y, shadow_w, 1, Color8(10, 8, 6, 200))
	if kind != "tank" and kind != "humvee":
		return
	if absf(dx) + absf(dy) < 0.2:
		return
	var back_x := 0
	var back_y := 0
	if absf(dx) < absf(dy) * 0.38:
		back_y = -1 if dy >= 0.0 else 1
	else:
		back_x = -1 if dx >= 0.0 else 1
	var reach := (int(ch / 2.0) + 2) if back_y != 0 else int(cw / 3.0)
	var phase := (frame_index + slot * 3) % 5
	var bx := px + back_x * (reach + int(phase / 2.0)) + ((frame_index + slot) % 3) - 1
	var by := py + back_y * (reach + phase)
	_plot(im, bx, by, Color8(168, 146, 108, 150))
	_plot(im, bx - back_x, by - back_y, Color8(112, 102, 84, 120))
	if kind == "tank":
		_plot(im, bx + back_x, by + back_y, Color8(74, 76, 72, 130))


static func paint(im: Image, spec: Dictionary, frame_index: int, iso_units: Dictionary = {}) -> void:
	# 1a. Road-following isometric tactical routes (multi-waypoint NE/SE/SW/NW unit sprites)
	for route in spec.get("routes", []):
		var wps: Array = route.get("waypoints", [])
		if wps.size() < 2:
			continue
		var count := maxi(1, int(route.get("count", 2)))
		var period := maxi(60, int(route.get("period", 200)))
		var kind := str(route.get("kind", "tank"))
		var sheet: Image = iso_units.get(kind, null)
		for u in range(count):
			var t := fmod(float(frame_index + u * (period / maxi(1, count))), float(period)) / float(period)
			var smp := _route_sample(wps, t)
			var px := int(smp.x)
			var py := int(smp.y)
			var move_x := float(smp.dx)
			var move_y := float(smp.dy)
			if sheet != null and not sheet.is_empty():
				var n_dirs := 6 if (sheet.get_width() % 6 == 0 and sheet.get_width() / 6 >= sheet.get_height()) else 4
				var cw := int(sheet.get_width() / float(n_dirs))
				var ch := sheet.get_height()
				var dir_idx := _iso_dir_index(move_x, move_y, n_dirs)
				_ground_contact(im, px, py, cw, ch, move_x, move_y, kind, frame_index, u)
				im.blend_rect(sheet, Rect2i(dir_idx * cw, 0, cw, ch), Vector2i(px - int(cw / 2.0), py - int(ch / 2.0) - 1))
			else:
				_draw_iso_unit(im, px, py, kind, 1 if float(smp.dx) >= 0.0 else -1, frame_index + u * 3)

	# 1b. Legacy single-segment isometric convoys (when non-empty)
	for convoy in spec.get("convoys", []):
		var from_pt: Array = convoy.get("from", [80, 180])
		var to_pt: Array = convoy.get("to", [520, 260])
		var count := maxi(1, int(convoy.get("count", 3)))
		var period := maxi(48, int(convoy.get("period", 160)))
		var kind := str(convoy.get("kind", "tank"))
		var dir_x := 1 if int(to_pt[0]) >= int(from_pt[0]) else -1
		for u in range(count):
			var t := fmod(float(frame_index + u * (period / maxi(1, count))), float(period)) / float(period)
			var px := roundi(lerpf(float(from_pt[0]), float(to_pt[0]), t))
			var py := roundi(lerpf(float(from_pt[1]), float(to_pt[1]), t))
			_draw_iso_unit(im, px, py, kind, dir_x, frame_index + u * 3)

	# 2. Persistent strategic smoke plumes & smoldering embers
	for fire in spec.get("fires", []):
		var fx := int(fire[0])
		var fy := int(fire[1])
		var pulse := (frame_index / 3) % 2
		_rect(im, fx - 2, fy - 2, 4, 3, Color8(248, 148 + pulse * 48, 52, 255))
		_plot(im, fx, fy - 3, Color8(255, 224, 128, 255))
		for s in range(4):
			var sy := fy - 5 - ((frame_index / 3 + s * 4) % 16)
			var sx := fx + roundi(sin(float(frame_index) * 0.1 + float(s)) * 2.5)
			_rect(im, sx - 1, sy, 3, 2, Color8(48, 52, 60, 200))

	# 3. Periodic arcing artillery salvos & crisp ground blasts
	for s_idx in range(spec.get("salvos", []).size()):
		var salvo: Dictionary = spec["salvos"][s_idx]
		var src_pt: Array = salvo.get("from", [160, 140])
		var dst_pt: Array = salvo.get("to", [340, 210])
		var cyc := posmod(frame_index + s_idx * 19, 48)
		if cyc < 22:
			var t := float(cyc) / 22.0
			var arc_h := sin(t * PI) * 28.0
			var sx := roundi(lerpf(float(src_pt[0]), float(dst_pt[0]), t))
			var sy := roundi(lerpf(float(src_pt[1]), float(dst_pt[1]), t) - arc_h)
			_rect(im, sx - 1, sy - 1, 2, 2, Color8(255, 232, 136, 255))
			if cyc < 4:
				_rect(im, int(src_pt[0]) - 2, int(src_pt[1]) - 2, 5, 4, Color8(255, 196, 86, 255))
		elif cyc < 34:
			var rad := 3 + ((cyc - 22) / 2)
			var ex := int(dst_pt[0])
			var ey := int(dst_pt[1])
			_rect(im, ex - rad, ey - rad / 2, rad * 2, rad, Color8(236, 112, 48, 255))
			_rect(im, ex - rad / 2, ey - rad / 3, rad, maxi(2, rad / 2), Color8(255, 224, 118, 255))
