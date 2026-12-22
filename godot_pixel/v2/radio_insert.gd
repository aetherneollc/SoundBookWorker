extends RefCounted
# All measurements are in viewport pixels.
static func _r(im: Image, x: int, y: int, w: int, h: int, c: int) -> void:
	var box := Rect2i(x,y+120,w,h).intersection(Rect2i(0,120,320,180))
	if box.has_area():
		im.fill_rect(box,Color.hex((c<<8)|255))

static func _disk(im: Image,x: int,y: int,r: int,c: int) -> void:
	for j in range(-r,r+1):
		var dx := floori(sqrt(float(r*r-j*j)))
		_r(im,x-dx,y+j,dx*2+1,1,c)

static func _knob(im: Image,x: int,y: int,r: int,a: float) -> void:
	_disk(im,x+2,y+3,r+2,0x171519)
	_disk(im,x,y,r+1,0x998875)
	_disk(im,x,y,r,0x332e30)
	for j in range(24):
		var t := j*TAU/24.0
		_r(im,x+roundi(cos(t)*r),y+roundi(sin(t)*r),1,1,0xd1b38e if j>12 else 0x73614d)
	_disk(im,x,y,r-2,0x837972)
	_disk(im,x-1,y-1,r-3,0xbbb09a)
	_disk(im,x,y,r-4,0x665e58)
	_disk(im,x,y+1,r-5,0x4d4645)
	for k in range(3,r):
		_r(im,x+roundi(cos(a)*k),y+roundi(sin(a)*k),2,2,0xffce75)

static func paint(im: Image, f: int, duration: int, spec: Dictionary) -> void:
	var u := clampf(float(f)/maxi(1,duration),0.0,1.0)
	var signal_level := 0.0
	var on_air := false
	for p in spec.get("pulses",[]):
		var dt := f-int(p)
		if dt>=0:
			on_air = on_air or dt<4
			signal_level = maxf(signal_level,exp(-maxi(0,dt-3)*0.34))
	var rng := RandomNumberGenerator.new()
	rng.seed = 112310
	_r(im,0,0,320,180,0x492d28)
	for i in range(700):
		_r(im,rng.randi_range(-42,319),rng.randi_range(0,179),rng.randi_range(2,62),1,[0x59362b,0x382426,0x693f2f,0x4e3029][i%4])
	for y in [21,69,122,167]:
		_r(im,0,y,320,2,0x24191d)
		_r(im,0,y+2,320,1,0x976042)
	# Coiled lead and cast metal carry handle.
	for i in range(87):
		var x := 211+i
		var y := roundi(9+sin(i*.65)*5+.004*i*i)
		_disk(im,x,y,3,0x171419)
		_r(im,x,y-2,1,1,0x877060)
	_r(im,78,5,119,24,0x1a171a)
	_r(im,85,13,105,14,0x482d28)
	_r(im,79,6,117,1,0x9b8367)
	for i in range(90,189,4):
		_r(im,i,8,2,4,0x443831)
	_r(im,25,32,285,126,0x23191a)
	_r(im,20,25,283,125,0x131317)
	_r(im,24,19,274,128,0x211c1e)
	_r(im,24,21,273,10,0x655c50)
	_r(im,24,21,273,2,0xba9369)
	_r(im,23,31,277,111,0x938066)
	_r(im,24,33,274,108,0x3b403c)
	_r(im,26,35,270,103,0x55574b)
	for i in range(360):
		_r(im,rng.randi_range(26,292),rng.randi_range(35,137),rng.randi_range(1,4),1,[0x675e4d,0x393c35,0x746754][i%3])
	for x in [22,286]:
		_r(im,x,23,13,121,0x262328)
		_r(im,x+2,24,8,116,0x393638)
		_r(im,x+1,23,10,2,0x8a7766)
		for y in [34,131]:
			_disk(im,x+6,y,4,0x121316)
			_disk(im,x+6,y-1,3,0x948473)
			_r(im,x+4,y-1,5,1,0x31282a)
	# Loudspeaker with a recessed grille.
	_r(im,41,42,86,91,0x89836b)
	_r(im,41,41,86,91,0x211f21)
	_disk(im,84,86,39,0x121418)
	for j in range(45,131,5):
		_r(im,44,j,80,2,0x454841)
		_r(im,44,j,80,1,0x656250)
	for x in [49,118]:
		_r(im,x,42,2,87,0x363632)
	# Amber tuning glass, engraved scale and moving red cursor.
	_r(im,135,42,143,44,0xa49070)
	_r(im,134,41,144,44,0x1c1c20)
	_r(im,138,45,136,35,0x694329)
	_r(im,140,47,132,31,0xcd8d46)
	_r(im,142,49,128,26,0xeaae5b)
	for j in range(49):
		_r(im,146+roundi(j*2.5),52,1,10 if j%6==0 else 5,0x62422d)
	_r(im,144,64,124,1,0x684932)
	for j in range(9):
		_r(im,145+15*j,69,6,2,0x986139)
	var pos := roundi(172+39*smoothstep(0.0,.44,u)+2*sin(f*.29))
	_r(im,pos,46,2,32,0x9f3423)
	_r(im,pos-2,46,6,4,0x6c2f23)
	_r(im,145,48,71,1,0xffdb83)
	# Spring return meter, relay indicator and volume controls.
	_r(im,136,94,53,34,0x241f20)
	_r(im,139,97,47,27,0xd2ae79)
	_r(im,174,99,10,4,0xb34b33)
	for j in range(11):
		_r(im,142+j*4,99,1,4 if j%2==0 else 2,0x543428)
	var needle := -0.8+signal_level*1.59+0.075*sin(f*.9)
	for j in range(21):
		_r(im,162+roundi(sin(needle)*j),121-roundi(cos(needle)*j),1,2,0x382b27)
	_disk(im,162,121,3,0x483530)
	_disk(im,203,100,8,0x282324)
	_disk(im,203,100,6,0xff5c22 if on_air else 0x75372c)
	_disk(im,202,99,3,0xffef9b if on_air else 0xb76845)
	for j in range(5):
		_r(im,196+j*4,125-j*2,3,4+j*2,0xffba52 if signal_level*6>j+.4 else 0x2e2926)
	_knob(im,231,113,12,-1.2)
	_knob(im,263,111,17,-2.8+1.5*smoothstep(0.0,.44,u))
	for j in range(7):
		_r(im,61+j*29+roundi(f*.15),posmod(29*j-roundi(f*.25),151),1,1,0xdbc491)
