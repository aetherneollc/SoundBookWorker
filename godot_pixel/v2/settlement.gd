extends RefCounted

# The depot uses a single clock across cuts. Actors appear in depth order at the crossing.
static var people: Dictionary = {}
static var town: Image
static var walkers: Image
static var vans: Dictionary = {}

static func _box(im: Image, x: int, y: int, w: int, h: int, c: int) -> void:
	var b := Rect2i(x,y,w,h).intersection(Rect2i(0,0,640,360))
	if b.has_area():
		im.fill_rect(b,Color.hex(c*256+255))

static func _person(style: int, step: int, flip: bool) -> Image:
	var k := style*100+step*2+int(flip)
	if people.has(k):
		return people[k]
	var i := 0 if step==0 else 2
	var img := walkers.get_region(Rect2i(120*maxi(0,step-1),96*i,120,96))
	img.resize(26,21,Image.INTERPOLATE_LANCZOS)
	var coat: Color = [Color("237877"),Color("a63722"),Color("eed2a1"),Color("36517b"),Color("80533d")][style%5]
	for y in range(21):
		for x in range(26):
			var c := img.get_pixel(x,y)
			if c.a < 0.37:
				img.set_pixel(x,y,Color.TRANSPARENT)
				continue
			if y>=7 and y<=13 and c.v>.18:
				c=coat*clampf(c.v*1.85,.33,1.25)
			c.a=1.0
			img.set_pixel(x,y,c)
	if flip:
		img.flip_x()
	people[k]=img
	return img

static func _draw_person(im: Image, pt: Vector2, style: int, walk: bool, flip: bool, f: int, parcel: bool) -> void:
	var x := roundi(pt.x)
	var y := roundi(pt.y)
	var step := 1+posmod(f/2,19) if walk else 0
	var img := _person(style,step,flip)
	for j in range(4):
		_box(im,x-4-j,y-j,8,1,0x885039)
	im.blend_rect(img,Rect2i(0,0,26,21),Vector2i(x-(13 if flip else 12),y-20))
	if parcel:
		var bx := x-8 if flip else x+1
		_box(im,bx,y-10,8,7,0x45291e)
		_box(im,bx+1,y-9,6,5,0xae6631)
		_box(im,bx+1,y-10,6,2,0xffd386)
		_box(im,bx+3,y-10,1,6,0xffcd73)

static func _trip(items: Array, a: Vector2, b: Vector2, t: int, travel: int, pause: int, style: int, loaded: bool) -> void:
	var u := posmod(t,2*(travel+pause))
	var back := u>=travel+pause
	var phase := u%(travel+pause)
	var ratio := minf(1,float(phase)/travel)
	var pos := b.lerp(a,ratio) if back else a.lerp(b,ratio)
	items.append({"p":pos,"walk":phase<travel,"flip":(b.x<a.x)!=back,"style":style,"load":loaded and not back and phase<travel})

static func _van(im: Image, p: Vector2, south: bool, f: int, moving: bool, slot: int, tick: int) -> void:
	var img: Image=vans[south]
	var x := roundi(p.x)
	var y := roundi(p.y)
	for i in range(10):
		_box(im,x-12,y-14+i*3,23,3,0x814930)
	im.blend_rect(img,Rect2i(Vector2i.ZERO,img.get_size()),Vector2i(x-img.get_width()/2,y-img.get_height()/2))
	# Roof markings and cargo are attached to the moving vehicle, not the camera.
	if not south and slot==0:
		_box(im,x-7,y-3,14,12,0x544035)
		_box(im,x-6,y-3,12,11,0xe9d7ad)
		_box(im,x-2,y-2,4,9,0xa62d19)
		_box(im,x-5,y+1,10,3,0xbb3420)
	elif not south and slot==1:
		_box(im,x-8,y-4,16,16,0x392d29)
		for j in range(4):
			if j>=2 and tick>=255:
				continue
			var bx := x-7+j%2*7
			var by := y-3+j/2*7
			_box(im,bx,by,6,6,0xba6433)
			_box(im,bx,by,6,2,0xffcd76)
			_box(im,bx+2,by,1,6,0x7d4629)
	elif not south:
		_box(im,x-7,y-4,14,15,0x223337)
		_box(im,x-6,y-4,12,13,0x286260)
		for j in range(3):
			_box(im,x-6,y-4+j*6,12,1,0x95ac88)
	if moving:
		for i in range(25):
			var age := posmod(f+17*i,28)
			var px := x+(1 if i%2 else -1)*(6+posmod(i*5,4)+age/6)
			var py := y+(-1 if south else 1)*(14+age)
			_box(im,px,py,2,1,0xffd48f if age<11 else 0xd18a4e)
	else:
		for dx in [-6,6]:
			_box(im,x+dx,y+14,3,2,0xffc138 if f%24<11 else 0x8e3622)

static func _air(im: Image, t: int) -> void:
	for i in range(16):
		var age := posmod(t+17*i,91)
		var x := 592+age/4+roundi(sin(i*1.73+age*.04)*3)
		var y := 36-age/2
		for j in range(5):
			_box(im,x+j%3,y+j/3,2,1,0xcb9569 if age>40 else 0x8c6555)
	for i in range(6):
		var bx := posmod(t*2+i*16,1050)-90
		var by := 28+roundi(19*sin(t*.014))+absi(i-2)*10+i*3
		var wing := roundi(sin((t+i*5)*.52)*2)
		for j in range(-4,5):
			var y := by+roundi(wing*absf(j)*.25)
			_box(im,bx+j,y,1,1,0x352538)
		_box(im,bx,by,2,2,0x402939)
	for i in range(9):
		var x := 426+posmod(i*79+t/3,139)
		_box(im,x,254-roundi((x-426)*.45),3,1,0xf5dc9a)

static func paint(im: Image, t: int, assets: Dictionary) -> void:
	if town==null:
		town=assets.town
		walkers=assets.walkers
		for south in [false,true]:
			var sheet: Image=assets.humvee
			var w := sheet.get_width()/6
			var car := sheet.get_region(Rect2i((5 if south else 4)*w,0,w,sheet.get_height()))
			car.resize(roundi(w*34.0/car.get_height()),34,Image.INTERPOLATE_BILINEAR)
			vans[south]=car
	im.blit_rect(town,Rect2i(0,0,640,360),Vector2i.ZERO)
	var items: Array=[]
	# Residents at the produce stalls, the western gate, and the clinic.
	for j in range(5):
		_trip(items,Vector2(53+j*33,158+j%2*10),Vector2(174+j*19,158+j%2*10),t+87*j,135+j*7,56,j,true)
	for j in range(4):
		_trip(items,Vector2(387+j*11,158+j*5),Vector2(499+j*28,158+j*5),t+71*j,154,43,j+1,j%2==0)
	for j in range(3):
		_trip(items,Vector2(80+j*31,306-j*9),Vector2(112+j*26,291-j*11),t+31*j,67,77,j+1,false)
	_trip(items,Vector2(225,340),Vector2(256,309),t,67,66,2,true)
	_trip(items,Vector2(449,315),Vector2(487,346),t+25,54,93,0,true)
	_trip(items,Vector2(366,113),Vector2(378,86),t,43,65,2,false)
	# Northern relief convoy. The lead vehicle waits while two porters collect parcels.
	var tick := posmod(t+76,624)
	var hold := tick>=172 and tick<352
	var progress := tick if tick<172 else maxi(172,tick-180)
	var cy := 386.0-progress*1.18
	for j in range(3):
		items.append({"p":Vector2(337,cy+j*47),"slot":j,"south":false,"moving":not hold})
	for i in range(2):
		var dock := Vector2(352,220+i*13)
		var base := Vector2(364+i*8,143+i*7)
		var u := clampf((tick-174-i*10)/70.0,0,1)
		var v := clampf((tick-260-i*10)/75.0,0,1)
		var pos := base.lerp(dock,u-v)
		pos.x=minf(pos.x,354.0+maxf(0,176-pos.y)*.52)
		items.append({"p":pos,"walk":u>v and (u<1 or v>0),"flip":v==0,"style":2+i,"load":u==1 and v<1})
	items.append({"p":Vector2(301,posmod(t-306,624)*1.47-38),"south":true,"moving":true})
	items.sort_custom(func(a,b): return a.p.y<b.p.y)
	for item in items:
		if item.p.y < -22 or item.p.y>384:
			continue
		if item.has("south"):
			_van(im,item.p,item.south,t,item.moving,item.get("slot",0),tick)
		else:
			_draw_person(im,item.p,item.style,item.walk,item.flip,t+item.style*11,item.load)
	# Empty crates accumulate on the clinic apron as workers return.
	for j in range(2 if tick>342 else 0):
		var bx := 382+j*9
		_box(im,bx,135,9,8,0x482719)
		_box(im,bx+1,135,7,6,0xaf5b2a)
		_box(im,bx+1,135,7,1,0xfed382)
		_box(im,bx+3,136,1,5,0xe49748)
	_air(im,t)
