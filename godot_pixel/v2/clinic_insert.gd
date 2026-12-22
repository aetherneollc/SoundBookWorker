extends RefCounted
## Sliding clinic door, with a lit room behind it. Coordinates are local to the shot.

static func box(im: Image, x: int, y: int, w: int, h: int, c: int) -> void:
	var b := Rect2i(x,y+120,w,h).intersection(Rect2i(0,120,320,180))
	if b.has_area():
		im.fill_rect(b, Color.hex((c << 8) | 255))

static func bolt(im: Image, x: int, y: int) -> void:
	box(im,x-1,y-1,4,4,0x171521)
	box(im,x-1,y-1,3,3,0x786463)
	box(im,x-1,y-1,2,1,0xc0a07a)

static func paint(im: Image, f: int, duration: int, spec: Dictionary) -> void:
	var rng := RandomNumberGenerator.new()
	rng.seed = 28541
	var u := float(f)/maxi(1,duration-1)
	var beat := str(spec.get("beat","closed"))
	var latch := smoothstep(0.24,0.65,u) if beat=="unlock" else 0.0
	var gap := 0
	if beat=="crack":
		gap = roundi(4*smoothstep(0.29,0.76,u))
	elif beat=="unlock":
		gap = 4
	elif beat=="open":
		gap = 4+roundi(87*smoothstep(0.09,0.85,u))
	elif beat=="lit":
		gap = 91
	var knock := 0
	for p in spec.get("pulses",[]):
		if f-int(p) in [0,1,3]:
			knock = 1
	box(im,0,0,320,180,0x171621)
	# Distant infirmary, amber backlight, shelves, medicine bottles and hanging lamp.
	for i in range(21):
		box(im,112+i*2,0,106-i*4,165,0x523535+0x060402*i)
	for row in range(3):
		var by := 77+row*21
		box(im,157,by,69,5,0x45272a)
		for i in range(6):
			var bx := 160+10*i
			var bh := rng.randi_range(7,14)
			box(im,bx+2,by-bh-3,4,3,0x38232a)
			box(im,bx,by-bh,8,bh,0x653034 if i%2 else 0x594333)
			box(im,bx,by-bh+2,7,4,0xcd9661)
			box(im,bx+1,by-bh,1,bh,0xf4bb75)
	box(im,139,0,2,50,0x30202a)
	for i in range(9):
		box(im,134-i,45+i,12+2*i,1,0x422628)
	box(im,126,54,28,2,0xffce78)
	box(im,135,56,10,4,0xffefad)
	for y in range(62,150):
		var w := 5+roundi((y-62)*0.34)
		for x in range(maxi(118,140-w),mini(207,141+w)):
			if rng.randi_range(0,14)<3:
				box(im,x,y,1,1,0xd58a51)
	for j in range(35):
		var x := 120+posmod(j*37+f/5,85)
		var y := 39+posmod(j*23-f/3,108)
		box(im,x,y,1,1,0xffda8d)
	# Opening is clipped by a heavy jamb at either edge.
	var dx := 119+gap+knock
	box(im,dx,0,136,163,0x211f2b)
	for i in range(6):
		var x := dx+4+i*23
		box(im,x,0,22,163,0x443744 if i%2 else 0x493b46)
		box(im,x,0,1,161,0x796054)
		box(im,x+2,0,3,161,0x57434a)
		for j in range(44):
			box(im,x+rng.randi_range(2,20),rng.randi_range(-8,154),1,rng.randi_range(1,14),0x392e3b if j%3 else 0x604b4c)
	for y in [13,126]:
		box(im,dx,y,145,12,0x171723)
		box(im,dx,y+1,145,7,0x35333c)
		box(im,dx,y+1,145,1,0x76605a)
		for j in range(5):
			bolt(im,dx+10+j*27,y+4)
	# Frosted glazing and its grille.
	box(im,dx+21,33,75,40,0x211d26)
	box(im,dx+25,37,67,31,0x825045)
	for i in range(270):
		box(im,dx+rng.randi_range(25,88),rng.randi_range(38,64),3,2,0xa96345 if i%3 else 0xcd8555)
	for x in range(27,93,13):
		box(im,dx+x,34,3,37,0x36252d)
	box(im,dx+22,50,72,3,0x38252c)
	box(im,dx,0,1,161,0xf8bc71 if gap>0 else 0x816051)
	for side in [0,227]:
		box(im,side,0,100,180,0x252030)
		for row in range(14):
			for col in range(4):
				var x: int = side+col*34-(row%2)*16
				var y := row*13
				var xx := maxi(side,x)
				var w := mini(x+32,side+99)-xx
				if w<=0:
					continue
				var c := 0x40313b+0x040303*rng.randi_range(0,5)
				box(im,xx,y,w,11,c)
				box(im,xx,y,w,1,0x74554d)
				box(im,xx,y+9,w,2,0x342935)
				for j in range(11):
					box(im,xx+rng.randi_range(0,w-1),y+rng.randi_range(2,8),1,1,c-0x100b07)
	for x in [99,218]:
		box(im,x,0,19,168,0x191823)
		box(im,x+3,0,10,166,0x38353c)
		box(im,x+3,0,2,166,0x776159)
		for y in [16,76,143]:
			bolt(im,x+7,y)
	# Green enamel clinic marker and conduit.
	box(im,38,0,6,40,0x211f2a)
	box(im,39,0,1,40,0x876c60)
	box(im,12,30,66,67,0x221b26)
	box(im,14,30,62,61,0x80735d)
	box(im,16,32,58,57,0x263537)
	box(im,18,34,54,53,0x314846)
	for i in range(4):
		var col := [0x395e53,0x437961,0x65af7b,0xabdc98][i] as int
		if f%89 in [17,18,21] and i==3:
			col = 0x659363
		box(im,34+i,38+i,21-2*i,45-2*i,col)
		box(im,22+i,50+i,45-2*i,21-2*i,col)
	for x in [20,69]:
		for y in [36,84]:
			bolt(im,x,y)
	# Bolt slides clear, door travels on the rail, warm light spills on the sill.
	var slide := dx+roundi(latch*25)
	if beat=="open" or beat=="lit":
		slide += 25
	box(im,dx+10,83,53,21,0x211f2b)
	box(im,dx+11,84,50,17,0x55464a)
	box(im,slide-13,88,48,9,0x15141d)
	box(im,slide-12,88,46,6,0x99745a)
	box(im,slide-11,88,45,2,0xd7ac78)
	box(im,slide+25,91,5,15,0x3c3034)
	box(im,slide+26,92,2,11,0xcf9359)
	box(im,106,85,9,15,0x312831)
	box(im,106,85,9,2,0xa77b59)
	box(im,218,74,102,45,0x2d2531)
	for i in range(3):
		box(im,229,79+12*i,91,9,0x544048)
		box(im,229,79+12*i,91,1,0x78594f)
	box(im,278,0,12,164,0x211f29)
	box(im,281,0,3,164,0x68524e)
	for y in [18,68,116,144]:
		box(im,275,y,18,5,0x302631)
		bolt(im,284,y+2)
	box(im,0,162,320,18,0x221c2a)
	for i in range(18):
		if gap>0:
			box(im,118-i,162+i,gap+i,1,0x95563a-i*0x050302)
		for j in range(8):
			box(im,rng.randi_range(0,319),162+i,6,1,0x44313b)
