extends RefCounted
## A folded street plan on a workbench. All marks are in paper coordinates.
static var _paper: Image
const ROUTE := [Vector2(46,125),Vector2(87,125),Vector2(87,101),Vector2(117,101),Vector2(117,78),Vector2(185,78),Vector2(185,101),Vector2(217,101),Vector2(217,54),Vector2(252,54)]

static func _box(im: Image, x: int, y: int, w: int, h: int, c: int) -> void:
	im.fill_rect(Rect2i(x,y,w,h),Color.hex(c*256+255))

static func _line(im: Image, a: Vector2, b: Vector2, c: int, size: int = 1) -> void:
	var n := maxi(1,ceili(a.distance_to(b)))
	for i in range(n+1):
		var p := a.lerp(b,float(i)/n)
		_box(im,roundi(p.x),roundi(p.y),size,size,c)

static func _ring(im: Image, x: int, y: int, r: int, c: int) -> void:
	for i in range(r*8):
		var v := Vector2.from_angle(i*TAU/(r*8))*r
		_box(im,x+roundi(v.x),y+roundi(v.y),1,1,c)

static func _build() -> Image:
	var raw := Image.create(320,180,false,Image.FORMAT_RGBA8)
	var rng := RandomNumberGenerator.new()
	rng.seed = 7168
	raw.fill(Color("debb80"))
	for i in range(160):
		_box(raw,rng.randi_range(12,273),rng.randi_range(12,151),rng.randi_range(4,27),rng.randi_range(3,13),0xd8b47d)
	for x in range(28,290,30):
		for y in range(33,145,24):
			if x<66 and y<81: continue
			if x>233 and y<76: continue
			_box(raw,x,y,27,19,0xc39c68)
			_box(raw,x+1,y+1,25,17,0xe5c58c)
			for k in range(6):
				if rng.randf()<.15: continue
				var bx := x+2+k%3*8
				var by := y+2+floori(k/3.0)*8
				_box(raw,bx,by,rng.randi_range(3,7),rng.randi_range(3,7),0xb59265 if rng.randf()<.6 else 0x9d815c)
	for j in range(3):
		_line(raw,Vector2(46+j,151),Vector2(208+j,12),0xf3d79d if j==1 else 0x937855)
	for y in range(6,172):
		var x := 150+roundi(12*sin(y*.056)+7*sin(y*.11))
		_box(raw,x-10,y,22,1,0x907957)
		_box(raw,x-9,y,20,1,0xe4c78c)
		_box(raw,x-6,y,14,1,0x60817a)
		_box(raw,x-4,y,10,1,0x85a59a)
		if y%7==0: _box(raw,x-2,y,4,1,0xb1bbb0)
	for y in [30,78,125]:
		_box(raw,123,y-3,55,7,0x665842)
		_box(raw,123,y-2,55,5,0xe9c988)
		for x in range(124,178,5): _box(raw,x,y-3,1,7,0x99734b)
	for x in range(24,295,4):
		_box(raw,x,154,2,1,0x775337)
		_box(raw,x,24,2,1,0x775337)
	for x in [24,295]: _box(raw,x,24,1,131,0x856442)
	_ring(raw,45,48,13,0x785538)
	_ring(raw,45,48,15,0xaf8755)
	_line(raw,Vector2(25,48),Vector2(65,48),0x866142)
	for i in range(-4,5):
		var h := 20-absi(i)*4
		_box(raw,45+i,48-h,1,h,0x44392e if i<=0 else 0x91603d)
		_box(raw,45+i,48,1,h,0xa16d42 if i<=0 else 0x664b36)
	for i in range(6):
		_box(raw,30+6*i,143,6,3,0x5e4937 if i%2==0 else 0xffdea2)
	_box(raw,30,147,36,1,0x735536)
	_ring(raw,252,54,14,0x8f392b)
	_ring(raw,253,53,15,0xae4930)
	_box(raw,249,44,7,21,0xa72b21)
	_box(raw,242,51,21,7,0xa72b21)
	_ring(raw,46,125,6,0x6a4434)
	_box(raw,44,123,5,5,0x633328)
	var result := Image.create(320,180,false,Image.FORMAT_RGBA8)
	for y in range(180):
		var wood := Color("543126").lightened(rng.randf()*.055)
		if y%42<=2: wood = Color("271b19")
		for x in range(320):
			var px := x-4+floori(y*.05)
			var py := y+8-floori(x*.05)
			var grain := rng.randf()
			var c := wood.darkened(grain*.15)
			if px>14 and px<311 and py>9 and py<177: c=Color("301e19")
			var rip := int(abs(sin(px*.083))*2+grain*2)
			if px>=12 and px<306 and py>7+rip and py<171-rip and px+py>31 and px-py<286:
				c = raw.get_pixel(px,py)
				if py<13 or py>165 or px<16 or px>302: c=c.darkened(.16)
				if px>110 and px<209: c=c.darkened(.085)
				if px in [110,208] or py==88: c=c.darkened(.23)
				if px in [111,209] or py==89: c=c.lightened(.35)
				if grain<.12: c=c.darkened(.14)
				if grain>.98: c=c.lightened(.23)
			var shade := clampf(Vector2((x-132)*.0036,(y-72)*.006).length()-.33,0.0,.65)
			result.set_pixel(x,y,c.darkened(shade*.84))
	# Lacquered carpenter pencil on the edge of the desk.
	for i in range(82):
		var y := 90+i
		var x := 311-floori(i*.51)
		var w := mini(8,1+floori(i*.55))
		_box(result,x+1,y+2,w+1,2,0x40271c)
		_box(result,x,y,w,1,0x33261f if i<5 else (0xe7ae67 if i<15 else 0x8d2c21))
		if i>=15: _box(result,x+1,y,2,1,0xd96038)
	return result

static func paint(im: Image, f: int, duration: int, spec: Dictionary) -> void:
	if _paper==null: _paper=_build()
	im.blit_rect(_paper,Rect2i(0,0,320,180),Vector2i(0,120))
	var u := smoothstep(.06,.83,float(f)/maxi(1,duration-1))
	var ratio := clampf(lerpf(float(spec.get("previous",0)),float(spec.get("progress",1)),u),0,1)
	var path := PackedVector2Array(ROUTE)
	var total := 0.0
	for k in range(1,path.size()): total+=path[k-1].distance_to(path[k])
	var remaining := total*ratio
	var point := Vector2i.ZERO
	var index := 0
	for k in range(1,path.size()):
		var n := roundi(path[k-1].distance_to(path[k]))
		for i in range(mini(n,floori(remaining))+1):
			var p := path[k-1].lerp(path[k],float(i)/n)
			point=Vector2i(roundi(p.x+4)-floori(p.y*.05),roundi(p.y)+112+floori(p.x*.05))
			if (index+i)%9<6:
				_box(im,point.x-1,point.y-1,3,3,0xa32c1b)
				_box(im,point.x,point.y,1,1,0xf35528)
		if remaining<=n: break
		index+=n
		remaining-=n
	_ring(im,point.x,point.y,6+floori(posmod(f,18)/3.0),0xc53719)
	_ring(im,point.x,point.y,4,0x7b241c)
	_box(im,point.x-2,point.y-2,5,5,0xff7628)
	_box(im,point.x-1,point.y-1,3,3,0xffedb6)
