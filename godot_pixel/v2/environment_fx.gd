extends RefCounted

# Everything uses world coordinates and absolute time. No state is carried in
# the player between frames, so a cached shot can start after a pane broke.
static func pixel(dst: Image, p: Vector2i, tint: Color, amount: float = 1.0) -> void:
	if p.x >= 0 and p.y >= 0 and p.x < dst.get_width() and p.y < dst.get_height():
		dst.set_pixelv(p, dst.get_pixelv(p).lerp(tint, clampf(amount, 0.0, 1.0)))

static func stroke(dst: Image, a: Vector2i, b: Vector2i, tint: Color, alpha: float) -> void:
	var length := maxi(1, maxi(absi(a.x-b.x), absi(a.y-b.y)))
	for i in range(length+1):
		pixel(dst, Vector2i(Vector2(a).lerp(Vector2(b), float(i)/length).round()), tint, alpha)

static func glass(dst: Image, cue: Dictionary, age: int) -> void:
	var pane := Rect2i(int(cue.rect[0]), int(cue.rect[1]), int(cue.rect[2]), int(cue.rect[3]))
	var center := Vector2i(int(cue.x), int(cue.y))
	var ice := Color8(192, 223, 248)
	for y in range(-9, 10):
		for x in range(-9, 10):
			var p := center + Vector2i(x, y)
			if pane.has_point(p) and x*x + y*y < 42 + posmod(x*17+y*7, 21):
				pixel(dst, p, Color8(4, 7, 24), 0.91)
	for i in range(13):
		var d := Vector2.from_angle(i*TAU/13.0 + sin(i*3.7)*0.14)
		var p := center + Vector2i(d*6.0)
		for j in range(1, 5):
			var q := center + Vector2i(d*(6+j*4) + d.orthogonal()*sin(i*2.1+j*3.5)*1.8)
			if not pane.has_point(q) or j > age+1:
				break
			stroke(dst, p, q, ice, 0.88-j*0.14)
			if j == 2 and i%2 == 0:
				var fork := q + Vector2i(d.rotated(0.72)*6.0)
				if pane.has_point(fork):
					stroke(dst, q, fork, ice, 0.48)
			p = q
	for i in range(32):
		var t := minf(float(age), 23)
		var vx := sin(i*8.3)*(0.7+(i%6)*0.37)
		var vy := 1.1 + (i%7)*0.63
		var floor_y := int(cue.ground)+i%9
		var fall := center.y - vy*t + 0.43*t*t
		var land := (vy + sqrt(vy*vy + 1.72*maxi(0,floor_y-center.y)))/0.86
		var bounce := maxf(0, t-land)
		var p := Vector2i(center.x+roundi(vx*(minf(t,land)+minf(bounce,5)*0.32)),
			roundi(minf(fall, floor_y) - maxf(0, bounce*(2.5-0.53*bounce))))
		pixel(dst, p, ice, 0.56+0.34*cos(i+t))
		if i%3 == 0:
			pixel(dst, p+Vector2i(1, 0 if bounce > 0 else 1), Color8(111,175,221), 0.75)

static func background(dst: Image, shot: Dictionary, frame: int) -> void:
	# Broken reflections use the graded storefront itself as the light source.
	var waterline := int(shot.get("wet_ground_y", 0))
	if waterline > 0 and waterline < dst.get_height():
		for y in range(waterline, dst.get_height()):
			var depth := y - waterline
			var source_y := waterline - 9 - depth * 2
			if source_y < 0 or (y * 13) % 7 < 2:
				continue
			var strength := (0.17 + 0.07*sin(y*8.4)) * exp(-depth/47.0)
			var offset := roundi(2.0*sin(y*5.4 + frame*0.21))
			for x in range(3, dst.get_width()-3, 2):
				var light := dst.get_pixel(x + offset, source_y)
				if light.v < 0.28 or sin(y*87.0 + x*0.22) < -0.55:
					continue
				for dx in range(2):
					var road := dst.get_pixel(x+dx, y)
					if road.v < 0.34:
						dst.set_pixel(x+dx, y, road.lerp(light, strength))
	for cue in shot.get("broken_glass", []):
		glass(dst, cue, frame-int(cue.frame))
	for cue in shot.get("interactions", []):
		var age := frame-int(cue.frame)
		if age < 0:
			continue
		if cue.kind == "glass_break":
			glass(dst, cue, age)
		if cue.kind == "flare" and age < 12:
			var light := Image.create_empty(1,1,false,Image.FORMAT_RGBA8)
			light.fill(Color(1.0,0.53,0.12,0.34*exp(-age/4.0)))
			light.resize(dst.get_width(), dst.get_height(), Image.INTERPOLATE_NEAREST)
			dst.blend_rect(light, Rect2i(Vector2i.ZERO, dst.get_size()), Vector2i.ZERO)

static func foreground(dst: Image, shot: Dictionary, frame: int) -> void:
	for cue in shot.get("interactions", []):
		var age := frame-int(cue.frame)
		if age < 0 or age > 19:
			continue
		var center := Vector2i(int(cue.x), int(cue.y))
		if cue.kind == "grit":
			# A short spray of dull, heavy fragments, with no glass glints or rings.
			for i in range(22):
				var t := age - i%3
				if t < 0:
					continue
				var h := t*(1.4+sin(i*4.1)*1.3-0.32*t)
				if h < 0:
					continue
				var p := center + Vector2i(roundi(t*sin(i*7.2)*2.5), -roundi(h))
				pixel(dst, p, Color8(192,151,114), 0.82-age*0.07)
		elif cue.kind == "splash":
			var light := bool(cue.get("light", false))
			var scale := 0.38 if light else (1.45 if cue.heavy else 1.0)
			if light and age > 9:
				continue
			for i in range(13 if light else 40):
				var t := age - i%4
				if t < 0:
					continue
				var dx := (1 if i%2 else -1)*(1.2+0.23*(i%9))*scale
				var h := t*(3.4+sin(i*3.17)*1.8+cos(i*7.1)-0.41*t)*scale
				if h < 0:
					continue
				var p := center + Vector2i(roundi(t*dx), -roundi(h))
				pixel(dst, p, Color8(181,226,255), 0.9-age*0.035)
				if t < 4:
					pixel(dst, p+Vector2i(0,1), Color8(92,162,225),0.75)
			for j in range(40):
				var d := Vector2.from_angle(j*TAU/40)
				var p := center + Vector2i(d.x*(age+2)*2.2*scale,d.y*(age+2)*0.28*scale)
				pixel(dst, p, Color8(120,191,242), 0.76-age*(0.08 if light else 0.038))
		elif cue.kind == "flare":
			for i in range(42):
				var d := Vector2.from_angle(i*2.39996)
				var r := (4.0+age*(3.4+sin(i)*1.7))/(1.0+age*0.045)
				var p := center + Vector2i(d*r) + Vector2i(0, int(age*age*0.045))
				var gold := Color8(255,197,64) if i%3 else Color8(255,246,186)
				stroke(dst,p,p-Vector2i(d*maxf(1.0,6.0-age*0.48)),gold,1.0-age/20.0)
			if age < 6:
				var r := 9-age
				for y in range(-r,r+1):
					var w := r-absi(y)
					stroke(dst,center+Vector2i(-w,y),center+Vector2i(w,y),Color8(255,245,177),1.0-age*0.14)
