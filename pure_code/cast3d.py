import gait
from raster import *
ink='181c29'; steel='626977'; boot='362931'; gold='ffb639'; chalk='fff3cf'; fire='ff4826'; blue='25deda'
def water_bucket():
    # The origin is the centre of the rim shared by the two grip targets.
    rod((0,-.329,0),(0,0,0),.165,'87989d',.228,32)
    rod((0,-.035,0),(0,.008,0),.235,'d6d9c9',sides=32)
    rod((0,.008,0),(0,.012,0),.217,'519cb1',sides=32)
    for s in (-1,1):
        rod((.123*s,-.29,0),(.165*s,-.03,0),.024,steel)

def crate():
 box(0,0,0,.48,.29,.26,gold)
 for s in (-1,1):
  box(.18*s,0,0,.045,.31,.28,ink)
  box(0,0,s*.137,.19,.13,.018,'245162')
  box(0,0,s*.15,.11,.028,.01,chalk)
  box(0,0,s*.15,.028,.096,.01,chalk)
 rod((-.08,.19,0),(.08,.19,0),.019,ink)
 for s in (-1,1):box(.075*s,.16,0,.023,.06,.022,ink)
def human(*args,**kw):
 from lighting import cast
 cast(_human,*args,**kw)
 _human(*args,**kw)
def _human(t,female=False,run=False,carry=False,look=0,reach=None,keeper=False,crank=None,profile=None,distance=None):
 coat='e5872f' if female else '367487'
 pants='384059' if female else '3b3941'
 scarf='e52b28' if female else 'e8ac4e'
 if keeper:coat,scarf,pants="577044","dacaab","383b36"
 if profile:coat,scarf=profile[1]["coat"],profile[1]["scarf"]
 if female:
  scale(.93,.93,.93)
 if run:
  travel=gait.SPEED*t if distance is None else distance
  phase,hip=gait.body(travel/(.93 if female else 1))
  ph=phase*2*pi
 else:
  hip=.928+.005*sin(t*3)
 for s in (-1,1):
  if run:
   dy,dz,pitch=gait.foot(phase+(s+1)*.25)
   x=s*.079
   knee=(x,*gait.knee(hip,dy,dz))
  else:
   dz=.084*s;dy=pitch=0
   x=s*.112
   knee=(x,(hip+.106)*.5,dz*.5-.046)
  ankle=(x,.106+dy,dz)
  if dy<.045:shadow(x,dz-.043,.213,.386)
  rod((x,hip,0),knee,.104,pants,.073)
  ball(*knee,.158,.163,.173,pants)
  rod(knee,ankle,.084,pants,.054)
  cuff=tuple(a*.72+b*.28 for a,b in zip(ankle,knee))
  rod(ankle,cuff,.075,boot)
  push(*ankle,pitch,X)
  move(-x,-dy-.106,-dz)
  ball(x,dy+.084,dz-.048,.153,.135,.303,boot)
  box(x,dy+.0245,dz-.046,.145,.049,.265,ink)
  pop()
 push(0,hip,0,-13 if run else (0 if reach is not None else -2),X)
 if run:rotate((2 if carry else 6)*cos(ph+.16),0,1,0)
 elif reach is None:rotate(1.7*sin(t*2),0,0,1)
 ball(0,.01,0,.39,.243,.283,pants)
 rod((0,.05,0),(0,.194,0),.161,coat,.15)
 push();scale(1,.98,.701)
 rod((0,.12,0),(0,.46,0),.148,coat,.212 if female else .243,18)
 pop()
 ball(0,.461,0,.437,.18,.251,coat)
 box(0,.263,.174,.287,.42,.163,boot)
 box(0,.32,.26,.246,.16,.03,pants)
 for s in (-1,1):
  x=s*.125
  rod((x,.47,-.092),(x*.76,.113,-.113),.027,ink)
  box(x,.31,-.143,.062,.043,.026,steel)
  box(x,.078,-.127,.085,.098,.066,boot)
 if keeper:
  for j in (0,.139):box(0,.213+j,-.143,.347,.036,.018,chalk)
 box(0,.094,-.138,.086,.046,.036,gold)
 for s in (-1,1):
  x=s*.207
  swing=-cos(ph+.16)*s if run else .12*sin(t*2)*s
  elbow=(s*.269,.227+.08*abs(swing),.082+.22*swing)
  palm=(s*.243,.254-.107*swing,-.196+.256*swing) if run else (s*.236,-.096,-.035)
  if carry:elbow=(s*.279,.206,-.053);palm=(s*.236,.215,-.309)
  if reach is not None:
   # Hand target in local metres, one on each grip.
   width,height,depth=reach
   palm=(s*width,height-hip,-depth)
   elbow=(s*.276,.202-.38*(.45-depth),-.38*depth)
  if crank is not None:
   palm=(s*.345*cos(crank),1.34-hip+s*.345*sin(crank),-.387)
   mid=[(v+w)*.5 for v,w in zip((x,.464,0),palm)]
   elbow=(mid[0]+s*.067,mid[1]-.095,mid[2]+.033)
  # Solve the elbow in the shoulder/wrist plane with the old pose as pole.
  shoulder=(x,.464,0)
  v=tuple(b-a for a,b in zip(shoulder,palm))
  length=max(.001,hypot(*v))
  mid=tuple(a+.5*b for a,b in zip(shoulder,v))
  pole=tuple(a-b for a,b in zip(elbow,mid))
  proj=sum(a*b for a,b in zip(pole,v))/length**2
  perp=tuple(a-proj*b for a,b in zip(pole,v))
  lift=sqrt(max(0,.301**2-.25*length**2))/max(.001,hypot(*perp))
  elbow=tuple(a+lift*b for a,b in zip(mid,perp))
  ball(x,.448,0,.164,.164,.187,coat)
  rod((x,.464,0),elbow,.084,coat,.061)
  ball(*elbow,.13,.139,.14,ink)
  rod(elbow,palm,.071,coat,.045)
  ball(*palm,.11,.13,.132,boot)
  for j in range(4):
   ball(palm[0]-.016*s,palm[1]-.038+j*.025,palm[2]-.047,.084,.031,.065,'513436')
  ball(palm[0]-.039*s,palm[1]+.05,palm[2]+.003,.047,.053,.085,boot)
  band=tuple(v*.65+w*.35 for v,w in zip(elbow,(x,.464,0)))
  rod(band,tuple(v*.52+w*.48 for v,w in zip(elbow,(x,.464,0))),.084,scarf)
  ball(.218*s,.461,-.003,.164,.084,.176,pants)
 if carry:
  push(0,.245,-.325);crate();pop()
 # layered collar, scarf tail and head
 rod((0,.47,0),(0,.65,0),.063,'c4805f')
 ball(0,.516,0,.341,.091,.275,scarf)
 push(0,.557,0,7,Z);ball(0,0,0,.298,.091,.249,scarf);pop()
 if female:
  v=(.119,.54,.116)
  for j in range(7):
   b=(.12+.052*sin(j*.75-t*6),.54-(.014 if run else .071)*j+.046*sin(t*8-j),.193+j*(.081 if run else .024))
   rod(v,b,.045,scarf,.042,6);v=b
 push(0,.724,0,look+(1.4 if run else 5)*sin(2*t))
 if run:rotate(10+1.2*sin(ph*2),*X)
 from faces import face
 face(female,keeper,profile[0] if profile else None)
 pop();pop()

@lru_cache(None)
def body(red):
 i=list_start()
 paint='bd2d1e' if red else 'd99a42'
 box(0,.447,0,1.73,.32,4.27,ink)
 box(0,.826,0,1.931,.605,4.36,paint)
 box(0,1.123,-1.534,1.91,.115,1.216,paint)
 box(0,1.404,.482,1.76,.632,2.617,'253643')
 push(0,1.428,-.964,23,X)
 box(0,0,0,1.803,.642,.069,'31435a')
 for s in [-1,1]:box(.884*s,0,0,.075,.688,.104,paint)
 for j in range(3):box(0,.149+j*.062,-.039,1.663,.034,.01,'516074')
 pop()
 box(0,1.739,.476,1.881,.122,2.771,paint)
 for s in (-1,1):
  box(.9*s,1.41,.48,.081,.604,2.722,paint)
  for j in range(2):
   box(.946*s,1.403,-.187+j*1.29,.031,.466,1.144,'293848')
   box(.951*s,1.571,-.187+j*1.29,.026,.042,1.112,'647582')
   box(.993*s,1.016,.24+j*1.26,.045,.049,.221,ink)
  box(.975*s,.835,0,.033,.084,4.294,ink)
  box(1.042*s,1.28,-.748,.269,.168,.157,ink)
  box(.74*s,1.863,.44,.053,.131,2.619,ink)
  for z in (-1.39,1.39):
   rod((.965*s,.436,z),(1.083*s,.436,z),.477,ink,sides=32)
   box(.975*s,.874,z,.197,.136,1.104,boot)
   box(.966*s,.681,z-.54,.128,.439,.112,boot)
   box(.966*s,.681,z+.54,.128,.439,.112,boot)
  box(.772*s,.947,-2.21,.338,.152,.117,'ffffdb')
  box(.823*s,.916,2.2,.213,.328,.084,'ff2e11')
 for j in range(5):
  box(0,.744+.067*j,-2.194,1.127,.042,.067,ink)
  box(0,1.904,-.588+j*.49,1.674,.046,.058,ink)
 for s in [-1,1]:
  box(.527*s,.685,-2.291,.061,.484,.066,ink)
  box(.53*s,.542,-2.365,.172,.099,.042,fire)
 box(0,.8,-2.295,1.12,.054,.066,ink)
 box(0,.539,-2.254,2.09,.179,.186,steel)
 box(0,.526,2.246,2.09,.179,.186,steel)
 box(0,1.311,1.989,1.864,.628,.392,ink)
 box(0,1.39,2.19,1.448,.331,.034,'425366')
 rod((0,.968,2.205),(0,.968,2.462),.417,ink, sides=28)
 rod((0,.968,2.463),(0,.968,2.486),.24,steel)
 for j in range(4):
  box(-.507+j*.338,1.921,-.716,.239,.123,.111,'fff6d2')
 if red:box(0,2.022,0,.94,.129,.316,fire)
 o.glEndList()
 return i

def truck(t,d,red=False):
 from lighting import cast
 cast(o.glCallList,body(red))
 push()
 velocity=min(1,max(0,(t-19)/3))*min(1,max(0,(55-t)/4)) if d else 0
 if red and t>=48:velocity=max(0,1-(t-48)/1.5)
 move(0,velocity*(.017*sin(d*1.28)+.009*sin(d*2.63)),0)
 rotate(velocity*.61*sin(d*.48),0,0,1)
 rotate(velocity*.47*sin(d*.81)-1.3*exp(-((t-(49.45 if red else 54.7))/.42)**2),1,0,0)
 o.glCallList(body(red))
 from signage import sign
 sign(0,.512,-2.368,.51,.128,'西 A·0936' if red else '西 C·2715','','274757','plate',180)
 for side in (-1,1):
  sign(.999*side,.972,-.277,.64,.154,'抢 修' if not red else '09','','39404a','plate',side*90)
 pop()
 for s in [-1,1]:
  for z in (-1.39,1.39):
   shadow(1.007*s,z,.54,.47)
   push(1.007*s,.421,z,-degrees(d/.42),X)
   rod((-.155,0,0),(.155,0,0),.422,'171723',sides=32)
   rod((.156*s,0,0),(.176*s,0,0),.258,steel)
   rod((.177*s,0,0),(.181*s,0,0),.174,ink)
   for j in range(6):
    rotate(60,1,0,0)
    box(.183*s,.128,0,.016,.147,.042,steel)
   pop()
