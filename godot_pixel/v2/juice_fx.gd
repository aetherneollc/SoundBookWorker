extends RefCounted
## Deterministic Metal-Slug-inspired arcade juice FX painter.
## Uses sprite-sheet explosions (no geometric circles), 14px bullet tracers,
## pixel-star muzzle bursts, bouncing brass shells, and frame-locked hit reactions.

static func _mix(n: int) -> int:
	var x := n & 2147483647
	x = (x ^ (x * 16777619)) & 2147483647
	x = (x ^ (x >> 13)) & 2147483647
	x = (x ^ (x * 2166136261)) & 2147483647
	return x


static func _plot(im: Image, x: int, y: int, color: Color) -> void:
	if x < 0 or y < 0 or x >= im.get_width() or y >= im.get_height():
		return
	im.set_pixel(x, y, color)


static func _line(im: Image, x0: int, y0: int, x1: int, y1: int, color: Color) -> void:
	var steps := maxi(absi(x1 - x0), absi(y1 - y0))
	for i in range(steps + 1):
		var t := float(i) / float(maxi(1, steps))
		_plot(im, roundi(lerpf(float(x0), float(x1), t)), roundi(lerpf(float(y0), float(y1), t)), color)


static func _rect(im: Image, x: int, y: int, w: int, h: int, color: Color) -> void:
	var box := Rect2i(x, y, w, h).intersection(Rect2i(0, 0, im.get_width(), im.get_height()))
	if box.has_area():
		im.fill_rect(box, color)


static func effective_frame(shot: Dictionary, frame: int) -> int:
	var frozen := frame
	for ev in shot.get("events", []):
		if str(ev.get("op", "")) != "effect" or str(ev.get("kind", "")) != "hit_stop":
			continue
		var start := int(ev.get("frame", 0))
		var length := maxi(1, int(ev.get("frames", 2)))
		if frame >= start and frame < start + length:
			frozen = start
			break
	return frozen


static func is_actor_flashing(shot: Dictionary, actor_id: String, frame: int) -> bool:
	## 1-frame strobe flash (ON, OFF, ON) so character silhouette & hit pose stay sharp.
	for ev in shot.get("events", []):
		if str(ev.get("op", "")) != "effect" or str(ev.get("kind", "")) != "hit_flash":
			continue
		if str(ev.get("actor", "")) != actor_id:
			continue
		var start := int(ev.get("frame", 0))
		var length := maxi(1, int(ev.get("frames", 2)))
		if frame >= start and frame < start + length:
			return ((frame - start) % 2) == 0
	return false


static func flash_mode(shot: Dictionary, actor_id: String, frame: int) -> int:
	## How a struck figure is shown on this frame. 0: as it is. 1: the whole figure white (the
	## first two frames of a hit). 2: flushed red (every other frame after that).
	for ev in shot.get("events", []):
		if str(ev.get("op", "")) != "effect" or str(ev.get("kind", "")) != "hit_flash":
			continue
		if str(ev.get("actor", "")) != actor_id:
			continue
		var start := int(ev.get("frame", 0))
		var length := maxi(1, int(ev.get("frames", 2)))
		if frame >= start and frame < start + length:
			var local := frame - start
			if local < 2:
				return 1
			return 2 if (local % 2) == 0 else 0
	return 0


static func impact_frame_local(shot: Dictionary, frame: int) -> int:
	## Frames into an "impact_frame" effect (the picture reduced to black and white silhouettes
	## for the instant a decisive blow lands), or -1 when none is showing.
	for ev in shot.get("events", []):
		if str(ev.get("op", "")) != "effect" or str(ev.get("kind", "")) != "impact_frame":
			continue
		var start := int(ev.get("frame", 0))
		if frame >= start and frame < start + maxi(1, int(ev.get("frames", 2))):
			return frame - start
	return -1


static func punch_in(shot: Dictionary, frame: int) -> Array:
	## [x, y] in the scene that a wide camera jumps in on while an "impact_zoom" effect lasts
	## (the middle of its rect), or [] when none is showing.
	for ev in shot.get("events", []):
		if str(ev.get("op", "")) != "effect" or str(ev.get("kind", "")) != "impact_zoom":
			continue
		var start := int(ev.get("frame", 0))
		if frame < start or frame >= start + maxi(1, int(ev.get("frames", 4))):
			continue
		var rect = ev.get("rect", null)
		if rect is Array and rect.size() >= 4:
			return [int(rect[0]) + int(rect[2]) / 2, int(rect[1]) + int(rect[3]) / 2]
	return []


static func compute_shake(shot: Dictionary, frame: int) -> Vector2i:
	## The camera is struck. With "facing" it kicks the way the blow travels, rebounds and
	## settles; without, it is thrown about. "amp" is the first kick in scene pixels (3 unless
	## given; an explosion's is 6).
	var ox := 0.0
	var oy := 0.0
	for ev in shot.get("events", []):
		if str(ev.get("op", "")) != "effect":
			continue
		var kind := str(ev.get("kind", ""))
		if kind != "screen_shake" and kind != "explosion":
			continue
		var start := int(ev.get("frame", 0))
		var length := maxi(1, int(ev.get("frames", 8)))
		var shake_len := mini(length, 14) if kind == "explosion" else length
		if frame < start or frame >= start + shake_len:
			continue
		var local := frame - start
		var amp := float(ev.get("amp", 6.0 if kind == "explosion" else 3.0))
		var decay := 1.0 - float(local) / float(maxi(1, shake_len))
		var mag := maxf(1.0, amp * decay * decay)
		var h := _mix(frame * 131 + start * 17)
		var push := int(ev.get("facing", 0)) if kind == "screen_shake" else 0
		var swing := 1.0 if local % 2 == 0 else -0.7
		if push != 0:
			ox += float(push) * swing * mag
			oy += float(((h >> 3) % 3) - 1) * mag * 0.45
		else:
			var angle := float(h % 628) / 100.0
			ox += cos(angle) * mag * swing
			oy += sin(angle) * mag * 0.8
	return Vector2i(roundi(ox), roundi(oy))


static func paint_effect(im: Image, kind: String, rect: Rect2i, local: int, length: int, ev: Dictionary, cam: Dictionary, explosion_sheet: Image = null) -> void:
	var dir := int(ev.get("facing", 1))
	if dir == 0:
		dir = 1
	match kind:
		"muzzle_flash":
			_muzzle_flash(im, rect, local, dir, ev)
		"shell_eject":
			_shell_eject(im, rect, local, dir)
		"hit_sparks":
			_hit_sparks(im, rect, local, dir)
		"parry_sparks":
			_parry_sparks(im, rect, local, dir)
		"wall_ricochet":
			_wall_ricochet(im, rect, local, dir)
		"armor_chips":
			_armor_chips(im, rect, local, dir)
		"explosion":
			_explosion(im, rect, local, length, explosion_sheet)
		"slash_arc":
			_slash_arc(im, rect, local, dir, ev)
		"impact_burst":
			_impact_burst(im, rect, local, length, dir, ev)
		"screen_flash":
			_screen_flash(im, cam, local, length, ev)
		"tracer":
			_tracer(im, rect, local, ev)
		"speed_lines":
			_speed_lines(im, cam, local, dir)
		"blood_burst":
			_blood_burst(im, rect, local, dir, ev)
		"blood_pool":
			_blood_pool(im, rect, local, ev)
		"dust_puff":
			_dust_puff(im, rect, local, dir)


const BLOOD_DARK := Color("680c12")
const BLOOD := Color("a4161a")
const BLOOD_BRIGHT := Color("d42c26")


static func _blood_burst(im: Image, rect: Rect2i, local: int, dir: int, ev: Dictionary) -> void:
	## Blood thrown out of a wound along the way the blow was travelling. The drops fall to the
	## ground line (the bottom of the rect unless "ground" says otherwise) and stay there as
	## stains for as long as the effect lasts.
	var cx := rect.position.x + rect.size.x / 2
	var cy := rect.position.y + rect.size.y / 2
	var ground := int(ev.get("ground", rect.position.y + rect.size.y))
	var amount := clampi(int(ev.get("amount", 16)), 4, 40)
	if local <= 1:
		_rect(im, cx - 2, cy - 2, 5, 5, BLOOD_BRIGHT)
		_rect(im, cx - 1 + dir * 2, cy - 1, 3, 3, BLOOD)
	var t := float(local + 1)
	for i in range(amount):
		var h := _mix(i * 71 + 13)
		var vx := float(dir) * (0.9 + float(h % 6) * 0.42) + float(((h >> 3) % 3) - 1) * 0.35
		var vy := -(0.5 + float((h >> 6) % 7) * 0.45)
		var px := cx + roundi(vx * t * 1.2)
		var py := cy + roundi(vy * t + 0.3 * t * t)
		var shade := BLOOD if i % 3 == 0 else (BLOOD_BRIGHT if i % 3 == 1 else BLOOD_DARK)
		if py >= ground:
			# Landed: where it first touched the ground, as a flat stain.
			var fall := (-vy + sqrt(vy * vy + 1.2 * float(ground - cy))) / 0.6
			var sx := cx + roundi(vx * fall * 1.2)
			_rect(im, sx, ground - (h >> 9) % 2, 2 + (h >> 11) % 2, 1, BLOOD_DARK if i % 2 == 0 else BLOOD)
		elif local < 5:
			_rect(im, px, py, 2, 2, shade)
		else:
			_plot(im, px, py, shade)
			_plot(im, px - dir, py - 1, BLOOD_DARK)


static func _blood_pool(im: Image, rect: Rect2i, local: int, ev: Dictionary) -> void:
	## A pool on the ground under a body: the rect's bottom is the ground line and its width the
	## pool's full width, reached after "grow" frames (at once when "grown" is set).
	var cx := rect.position.x + rect.size.x / 2
	var ground := rect.position.y + rect.size.y
	var full := maxi(6, rect.size.x)
	var grow := maxi(1, int(ev.get("grow", 48)))
	var width := full
	if not bool(ev.get("grown", false)):
		width = 4 + roundi(float(full - 4) * clampf(float(local) / float(grow), 0.0, 1.0))
	var half := width / 2
	_rect(im, cx - half * 7 / 10, ground - 1, half * 14 / 10, 1, BLOOD_DARK)
	_rect(im, cx - half, ground, width, 1, BLOOD)
	_rect(im, cx - half * 8 / 10, ground + 1, half * 16 / 10, 1, BLOOD_DARK)
	if width > 10:
		_rect(im, cx - half / 3, ground, half / 2, 1, BLOOD_BRIGHT)


static func _dust_puff(im: Image, rect: Rect2i, local: int, dir: int) -> void:
	## Dust kicked up at the feet by a skid, a landing or a body hitting the ground.
	var cx := rect.position.x + rect.size.x / 2
	var ground := rect.position.y + rect.size.y
	var pale := Color8(196, 180, 150, 255)
	var dim := Color8(146, 132, 112, 255)
	var t := float(local + 1)
	for i in range(9):
		var h := _mix(i * 53 + 7)
		var vx := float((h % 7) - 3) * 0.5 - float(dir) * 0.7
		var rise := float(1 + (h >> 4) % 3) * 0.45
		var px := cx + roundi(vx * t)
		var py := ground - 1 - roundi(rise * t - 0.02 * t * t)
		if local < 6:
			_rect(im, px, py, 2, 2, pale if i % 2 == 0 else dim)
		else:
			_plot(im, px, py, dim)


static func _bullet_tracer(im: Image, x0: int, y0: int, x1: int, y1: int, u0: float, u1: float, head_c: Color, tail_c: Color) -> void:
	# Short streak on [u0, u1], capped at 14px (2px white-hot head + 12px warm tail).
	var hx := lerpf(float(x0), float(x1), u1)
	var hy := lerpf(float(y0), float(y1), u1)
	var tx := lerpf(float(x0), float(x1), u0)
	var ty := lerpf(float(y0), float(y1), u0)
	var dx := hx - tx
	var dy := hy - ty
	var length := sqrt(dx * dx + dy * dy)
	if length > 14.0:
		var scale := 14.0 / length
		tx = hx - dx * scale
		ty = hy - dy * scale
		dx *= scale
		dy *= scale
		length = 14.0
	if length < 0.5:
		_plot(im, roundi(hx), roundi(hy), head_c)
		return
	_line(im, roundi(tx), roundi(ty), roundi(hx), roundi(hy), tail_c)
	var ux := dx / length
	var uy := dy / length
	_plot(im, roundi(hx), roundi(hy), head_c)
	_plot(im, roundi(hx - ux), roundi(hy - uy), head_c)


static func _muzzle_flash(im: Image, rect: Rect2i, local: int, dir: int, ev: Dictionary) -> void:
	var mx := rect.position.x + int(rect.size.x / 2)
	var my := rect.position.y + int(rect.size.y / 2)
	var core := Color8(255, 252, 220, 255)
	var gold := Color8(255, 214, 64, 255)
	var orange := Color8(255, 120, 32, 255)
	var tail := Color8(255, 176, 48, 255)

	# Directional pixel star: 3x3 core, tapered spike, ±35° prongs, a few sparks.
	var spike := 10 if local <= 0 else (8 if local == 1 else 6)
	var along := 4 if local <= 0 else 3
	var rise := 3 if local <= 0 else 2
	for i in range(1, spike + 1):
		var px := mx + dir * i
		_plot(im, px, my, gold)
		if i <= int(spike / 2):
			_plot(im, px, my - 1, gold)
	_line(im, mx + dir, my, mx + dir * along, my - rise, orange)
	_line(im, mx + dir, my, mx + dir * along, my + rise, orange)
	_plot(im, mx + dir * (spike + 2), my - 2, core)
	_plot(im, mx + dir * (spike + 1), my + 3, orange)
	if local <= 1:
		_plot(im, mx + dir * (along + 3), my + 1, gold)
	_rect(im, mx - 1, my - 1, 3, 3, core)

	var tx := mx + dir * 96
	var ty := my
	var tp = ev.get("target_pt", null)
	if tp is Array and tp.size() >= 2:
		tx = int(tp[0])
		ty = int(tp[1])
	var progress := float(clampi(local, 0, 2))
	var u0 := progress / 3.0
	var u1 := minf(1.0, u0 + 0.28)
	_bullet_tracer(im, mx, my, tx, ty, u0, u1, core, tail)


static func _shell_eject(im: Image, rect: Rect2i, local: int, dir: int) -> void:
	var sx := rect.position.x + rect.size.x / 2
	var sy := rect.position.y + rect.size.y / 2
	var ground_y := rect.position.y + rect.size.y
	var brass := Color8(242, 198, 74, 255)
	var glint := Color8(255, 244, 190, 255)
	var dark := Color8(18, 17, 22, 255)
	for i in range(2):
		var t := float(maxi(0, local - i * 2))
		var x := sx - dir * roundi(t * 2.2 + float(i * 4))
		var arc := -roundi(t * 2.8 - 0.35 * t * t)
		var y := sy + arc
		if y > ground_y:
			y = ground_y - mini(4, maxi(0, (y - ground_y) / 2))
		_plot(im, x, y - 1, dark)
		_plot(im, x, y, glint if (local + i) % 2 == 0 else brass)
		_plot(im, x + 1, y, brass)


static func _hit_sparks(im: Image, rect: Rect2i, local: int, dir: int) -> void:
	var cx := rect.position.x + rect.size.x / 2
	var cy := rect.position.y + rect.size.y / 2
	var white := Color8(255, 248, 210, 255)
	var orange := Color8(243, 143, 48, 255)
	var red := Color8(189, 62, 34, 255)
	if local <= 1:
		_line(im, cx - 5, cy - 5, cx + 5, cy + 5, white)
		_line(im, cx - 5, cy + 5, cx + 5, cy - 5, white)
		_rect(im, cx - 2, cy - 2, 5, 5, white)
	for i in range(12):
		var h := _mix(i * 97 + 31)
		var vx := float((h % 7) - 3) + float(dir) * 2.4
		var vy := float(((h >> 4) % 7) - 4)
		var t := float(local + 1)
		var px := cx + roundi(vx * t * 1.5)
		var py := cy + roundi(vy * t * 1.3 + 0.28 * t * t)
		var c := white if local < 2 else (orange if i % 2 == 0 else red)
		_rect(im, px, py, 2, 2, c)


static func _parry_sparks(im: Image, rect: Rect2i, local: int, dir: int) -> void:
	var cx := rect.position.x + rect.size.x / 2
	var cy := rect.position.y + rect.size.y / 2
	var white := Color8(255, 248, 210, 255)
	var gold := Color8(242, 210, 74, 255)
	var core := Color8(255, 252, 220, 255)
	var arm := 8 if local <= 0 else (6 if local < 3 else 4)
	_line(im, cx - arm, cy, cx + arm, cy, white)
	_line(im, cx, cy - arm, cx, cy + arm, white)
	_line(im, cx - arm + 2, cy - arm + 2, cx + arm - 2, cy + arm - 2, gold)
	_line(im, cx - arm + 2, cy + arm - 2, cx + arm - 2, cy - arm + 2, gold)
	_rect(im, cx - 1, cy - 1, 3, 3, core)
	for i in range(10):
		var h := _mix(i * 83 + local * 17 + 9)
		var vx := float((h % 9) - 4)
		var vy := float(((h >> 4) % 9) - 4)
		if absi(roundi(vx)) + absi(roundi(vy)) < 2:
			vx += float(dir) * 2.0
		var t := float(local + 1)
		var px := cx + roundi(vx * t * 1.7)
		var py := cy + roundi(vy * t * 1.7)
		var c := white if i % 2 == 0 else gold
		_plot(im, px, py, c)
		if local < 3:
			_plot(im, px + dir, py, core)


static func _wall_ricochet(im: Image, rect: Rect2i, local: int, dir: int) -> void:
	var cx := rect.position.x + rect.size.x / 2
	var cy := rect.position.y + rect.size.y / 2
	var white := Color8(255, 248, 210, 255)
	var orange := Color8(242, 140, 48, 255)
	var gold := Color8(242, 210, 74, 255)
	for i in range(7):
		var h := _mix(i * 59 + 11)
		var length := 4 + (h % 4)
		var rise := 2 + ((h >> 3) % 4)
		var x0 := cx + (h % 3) - 1
		var y0 := cy + ((h >> 2) % 3) - 1
		var x1 := x0 - dir * (length + local)
		var y1 := y0 - rise - local
		_line(im, x0, y0, x1, y1, orange if i % 2 else gold)
		_plot(im, x1, y1, white)
		if local < 2:
			_plot(im, x1 - dir, y1 - 1, white)
	if local <= 1:
		_rect(im, cx - 1, cy - 1, 2, 2, white)


static func _armor_chips(im: Image, rect: Rect2i, local: int, dir: int) -> void:
	var cx := rect.position.x + rect.size.x / 2
	var cy := rect.position.y + rect.size.y / 2
	var metal := Color8(208, 213, 222, 255)
	var dust := Color8(200, 170, 120, 255)
	var dark := Color8(58, 53, 68, 255)
	var spark := Color8(242, 210, 74, 255)
	for i in range(9):
		var h := _mix(i * 131 + 7)
		var vx := float((h % 9) - 4) + float(dir) * 1.4
		var vy := -float(2 + ((h >> 4) % 4))
		var t := float(local + 1)
		var px := cx + roundi(vx * t * 1.6)
		var py := cy + roundi(vy * t + 0.42 * t * t)
		var chip := metal if i % 3 == 0 else (dust if i % 3 == 1 else dark)
		if local == 0 and i % 4 == 0:
			chip = spark
		_rect(im, px, py, 2 if i % 2 == 0 else 1, 1, chip)
		_plot(im, px, py - 1, metal if local < 2 else dust)


static func _explosion(im: Image, rect: Rect2i, local: int, length: int, sheet: Image) -> void:
	var cx := rect.position.x + rect.size.x / 2
	var cy := rect.position.y + rect.size.y / 2
	if sheet != null and not sheet.is_empty():
		var frame_count := maxi(1, sheet.get_width() / 64)
		var idx := clampi(roundi(float(local) * float(frame_count) / float(maxi(1, length))), 0, frame_count - 1)
		var cell := sheet.get_region(Rect2i(idx * 64, 0, 64, mini(64, sheet.get_height())))
		im.blend_rect(cell, Rect2i(0, 0, cell.get_width(), cell.get_height()), Vector2i(cx - 32, cy - 32))
	else:
		# Detailed pixel fire/smoke puff fallback (no smooth circles!)
		var white := Color8(255, 244, 184, 255)
		var orange := Color8(224, 96, 40, 255)
		var smoke := Color8(69, 71, 82, 255)
		var r := 6 + local * 2 if local < 5 else maxi(4, 18 - local)
		for i in range(16):
			var h := _mix(i * 79 + local * 13)
			var dx := (h % (r * 2 + 1)) - r
			var dy := ((h >> 4) % (r * 2 + 1)) - r
			_rect(im, cx + dx, cy + dy, 4, 4, white if local < 3 else (orange if local < 8 else smoke))

	# Flying pixel debris chunks + scorch mark
	var scorch_y := rect.position.y + rect.size.y - 2
	_rect(im, cx - 14, scorch_y, 28, 3, Color8(20, 22, 28, 255))
	for d in range(8):
		var hd := _mix(d * 137 + 5)
		var vx := float((hd % 9) - 4) * 1.4
		var vy := -float(4 + ((hd >> 4) % 5))
		var t := float(local + 1) * 0.55
		var dx := cx + roundi(vx * t * 2.2)
		var dy := mini(scorch_y, cy + roundi(vy * t * 2.0 + 1.8 * t * t))
		_rect(im, dx, dy, 2, 2, Color8(251, 201, 82, 255) if local < 6 else Color8(89, 92, 104, 255))


static func _disc(im: Image, cx: int, cy: int, r: int, color: Color) -> void:
	for dy in range(-r, r + 1):
		var half := int(sqrt(float(r * r - dy * dy)))
		_rect(im, cx - half, cy + dy, half * 2 + 1, 1, color)


static func _slash_arc(im: Image, rect: Rect2i, local: int, dir: int, ev: Dictionary = {}) -> void:
	## The sweep of a blade: a crescent, thick in the middle and drawn out to points, that opens
	## along the cut from the top down and thins as it fades. The rect gives its size. "tone"
	## "blood" is for the cut that goes through a man.
	var cx := rect.position.x + rect.size.x / 2
	var cy := rect.position.y + rect.size.y / 2
	var r := maxi(12, mini(rect.size.x, rect.size.y) / 2)
	var white := Color8(250, 252, 255, 255)
	var pale := Color8(190, 226, 250, 255)
	var deep := Color8(96, 150, 214, 255)
	if str(ev.get("tone", "")) == "blood":
		pale = Color8(250, 150, 140, 255)
		deep = Color8(190, 40, 40, 255)
	var span := 1.5
	var thick := maxf(1.0, float(r) * 0.24 - float(local) * 0.9)
	var opened := clampf(float(local + 1) / 2.0, 0.0, 1.0)
	var steps := r * 3
	for i in range(steps + 1):
		var u := float(i) / float(steps)
		if u > opened:
			break
		var a := -span + 2.0 * span * u
		var width := maxi(1, roundi(thick * sin(u * PI)))
		for k in range(width):
			var rr := float(r) - float(k)
			var px := cx + dir * roundi(cos(a) * rr)
			var py := cy + roundi(sin(a) * rr)
			var c := deep
			if k == 0 and local < 3:
				c = white
			elif k < maxi(1, width / 2):
				c = pale
			_plot(im, px, py, c)
			_plot(im, px, py + 1, c)


static func _impact_burst(im: Image, rect: Rect2i, local: int, length: int, dir: int, ev: Dictionary) -> void:
	## The star a heavy blow throws out where it lands: a white core, spikes that shoot out and
	## thin, and a ring that opens around them. "size" is how long the spikes get; "tone" picks
	## the colours ("steel" for blade on blade, "blood", otherwise fire).
	var cx := rect.position.x + rect.size.x / 2
	var cy := rect.position.y + rect.size.y / 2
	var size := clampi(int(ev.get("size", 16)), 6, 56)
	var tone := str(ev.get("tone", "fire"))
	var core := Color8(255, 255, 240, 255)
	var mid := Color8(255, 220, 96, 255)
	var edge := Color8(255, 128, 40, 255)
	if tone == "steel":
		mid = Color8(200, 236, 255, 255)
		edge = Color8(120, 180, 255, 255)
	elif tone == "blood":
		mid = Color8(240, 70, 60, 255)
		edge = Color8(150, 20, 24, 255)
	var t := float(local) / float(maxi(1, length - 1))
	var outer := float(size) * (0.55 + 0.45 * minf(1.0, float(local + 1) / 2.0))
	var inner := float(size) * 0.9 * t
	var spikes := 10
	for i in range(spikes):
		var h := _mix(i * 61 + 17)
		var angle := (float(i) + float(h % 100) / 180.0) * TAU / float(spikes)
		var reach := outer * (0.6 + float((h >> 4) % 5) * 0.1)
		if i % 2 == 1:
			reach *= 0.62
		if cos(angle) * float(dir) > 0.3:
			reach *= 1.35
		if reach <= inner:
			continue
		var x0 := cx + roundi(cos(angle) * inner)
		var y0 := cy + roundi(sin(angle) * inner * 0.8)
		var x1 := cx + roundi(cos(angle) * reach)
		var y1 := cy + roundi(sin(angle) * reach * 0.8)
		_line(im, x0, y0, x1, y1, mid if local < 2 else edge)
		if local < 3 and i % 2 == 0:
			_line(im, x0, y0 + 1, x1, y1 + 1, core if local < 1 else mid)
			_line(im, x0 + 1, y0, x1 + 1, y1, core if local < 1 else mid)
	if local < 3:
		_disc(im, cx, cy, maxi(2, size / 4 - local), core)
	if local >= 1:
		var ring := float(size) * (0.35 + 0.75 * t)
		for i in range(28):
			if (i + local) % 3 == 0:
				continue
			var a := float(i) * TAU / 28.0
			_plot(im, cx + roundi(cos(a) * ring), cy + roundi(sin(a) * ring * 0.8), mid if local < 4 else edge)


static func _screen_flash(im: Image, cam: Dictionary, local: int, length: int, ev: Dictionary) -> void:
	## The whole picture washed with light for a frame or two: a shot going off, steel meeting
	## steel, an explosion. "strength" is how much of the picture it covers at its brightest.
	var strength := clampf(float(ev.get("strength", 0.55)), 0.05, 1.0) * (1.0 - float(local) / float(maxi(1, length)))
	var tone := Color(1.0, 0.98, 0.92, strength)
	if str(ev.get("tone", "")) == "red":
		tone = Color(0.78, 0.1, 0.1, strength)
	var w := int(cam.get("w", 320))
	var h := int(cam.get("h", 180))
	if w <= 0 or h <= 0:
		return
	var wash := Image.create_empty(w, h, false, Image.FORMAT_RGBA8)
	wash.fill(tone)
	im.blend_rect(wash, Rect2i(0, 0, w, h), Vector2i(int(cam.get("x", 0)), int(cam.get("y", 0))))


static func _tracer(im: Image, rect: Rect2i, local: int, ev: Dictionary) -> void:
	## The line a bullet draws from the muzzle (the middle of the rect) to "target_pt": whole and
	## white-hot on the frame of the shot, broken and fading after it.
	var tp = ev.get("target_pt", null)
	if not (tp is Array and tp.size() >= 2):
		return
	var x0 := rect.position.x + rect.size.x / 2
	var y0 := rect.position.y + rect.size.y / 2
	var x1 := int(tp[0])
	var y1 := int(tp[1])
	var hot := Color8(255, 252, 226, 255)
	var warm := Color8(255, 196, 88, 255)
	if local <= 0:
		_line(im, x0, y0, x1, y1, hot)
		_line(im, x0, y0 + 1, x1, y1 + 1, warm)
		return
	var steps := maxi(absi(x1 - x0), absi(y1 - y0))
	for i in range(steps + 1):
		if ((i / 5) + local) % 3 != 0:
			continue
		var u := float(i) / float(maxi(1, steps))
		_plot(im, roundi(lerpf(float(x0), float(x1), u)), roundi(lerpf(float(y0), float(y1), u)), warm)


static func paint_scope(im: Image, cam: Dictionary, local: int, length: int, ev: Dictionary) -> void:
	## The picture as a telescopic sight shows it: black all round a circle of it, fine
	## cross-hairs with posts and dots, the glass darker toward its rim. The glass is in the
	## middle of the view and what it is on is "aim" (a point of the scene; the middle of the
	## view when not given): the scene is moved under it, so the man aimed at is in the middle
	## even where the camera could not go (it stops at the edge of the scene). What is seen
	## drifts with the rifleman's breathing ("sway", scene pixels) and has come to rest by the
	## frame he fires ("fire", counted from the start of the effect); the shot throws the rifle
	## up and it comes back down.
	var cx0 := int(cam.get("x", 0))
	var cy0 := int(cam.get("y", 0))
	var w := int(cam.get("w", 320))
	var h := int(cam.get("h", 180))
	if w <= 0 or h <= 0:
		return
	var fire := int(ev.get("fire", length))
	var sway := float(ev.get("sway", 3.0))
	var unsteady := clampf(1.0 - float(local) / float(maxi(1, fire)), 0.0, 1.0)
	var ox := (sin(float(local) * 0.23) + cos(float(local) * 0.11)) * sway * unsteady
	var oy := sin(float(local) * 0.17 + 1.3) * sway * 0.8 * unsteady
	if local >= fire:
		var since := float(local - fire)
		oy -= 8.0 * exp(-since * 0.5)
		ox += (2.0 if (local - fire) % 2 == 0 else -2.0) * exp(-since * 0.8)
	var ax := float(cx0) + float(w) * 0.5
	var ay := float(cy0) + float(h) * 0.5
	var aim = ev.get("aim", null)
	if aim is Array and aim.size() >= 2:
		ax = float(aim[0])
		ay = float(aim[1])
	var r := float(mini(w, h)) * 0.45
	var black := Color8(4, 5, 7, 255)
	# From the shooter's own eyes the scene does not move: the picture is already what he sees
	# down the barrel, so the glass only adds the rim, the hairs and the sway of his breathing.
	# The third-person sight moves the scene under the glass instead, so that the man aimed at
	# is in the middle even where the camera could not go.
	if not bool(ev.get("first_person", false)):
		# The part of the scene the sight is on is put where the view is; past the edge of the
		# scene there is nothing to see.
		var from_x := roundi(ax + ox - float(w) * 0.5)
		var from_y := roundi(ay + oy - float(h) * 0.5)
		if from_x != cx0 or from_y != cy0:
			var seen := Image.create(w, h, false, im.get_format())
			seen.fill(black)
			seen.blit_rect(im, Rect2i(from_x, from_y, w, h), Vector2i.ZERO)
			im.blit_rect(seen, Rect2i(0, 0, w, h), Vector2i(cx0, cy0))
	var ccx := float(cx0) + float(w) * 0.5
	var ccy := float(cy0) + float(h) * 0.5
	var rim := Color8(30, 34, 40, 255)
	var hair := Color8(10, 12, 14, 255)
	var iw := im.get_width()
	var ih := im.get_height()
	# Painted a little past the view on every side: a kick of the camera uncovers only more black.
	var pad := 12
	for py in range(maxi(0, cy0 - pad), mini(ih, cy0 + h + pad)):
		var dy := float(py) + 0.5 - ccy
		for px in range(maxi(0, cx0 - pad), mini(iw, cx0 + w + pad)):
			var dx := float(px) + 0.5 - ccx
			var d := sqrt(dx * dx + dy * dy)
			if d > r:
				im.set_pixel(px, py, black)
				continue
			if d > r - 1.6:
				im.set_pixel(px, py, rim)
				continue
			var adx := absf(dx)
			var ady := absf(dy)
			# Fine hairs with a gap where they would cross; thick posts in from the rim at the
			# sides and the bottom; dots along the level hair to measure by.
			var on_hair := (ady < 0.6 and adx > 2.5) or (adx < 0.6 and ady > 2.5)
			on_hair = on_hair or (ady < 1.6 and adx > r * 0.6) or (adx < 1.6 and dy > r * 0.6)
			on_hair = on_hair or (ady < 1.6 and adx > 5.0 and adx < r * 0.56 and int(adx) % 8 == 0)
			if on_hair:
				im.set_pixel(px, py, hair)
			elif d > r * 0.7:
				var p := im.get_pixel(px, py)
				var keep := 1.0 - (d / r - 0.7) / 0.3 * 0.55
				im.set_pixel(px, py, Color(p.r * keep, p.g * keep, p.b * keep, p.a))


static func _speed_lines(im: Image, cam: Dictionary, local: int, dir: int) -> void:
	var cx := int(cam.get("x", 0))
	var cy := int(cam.get("y", 0))
	var cw := int(cam.get("w", 320))
	var ch := int(cam.get("h", 180))
	var c1 := Color8(238, 242, 245, 255)
	var c2 := Color8(142, 163, 179, 255)
	for i in range(12):
		var h := _mix(i * 401 + local * 29)
		var y := cy + 6 + (h % maxi(8, ch - 12))
		var len_px := 18 + (h >> 5) % 28
		var x0 := cx + ((h >> 9) % maxi(10, cw - len_px))
		_line(im, x0, y, x0 + dir * len_px, y, c1 if i % 3 == 0 else c2)
