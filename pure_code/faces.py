from raster import *
from sound import mouth
clock=0
speaker=''
voice_time=0
def animate(time,name,audio_time=None):
 global clock,speaker,voice_time
 voice_time=time if audio_time is None else audio_time
 clock=time
 speaker=name

def face(female,old,actor=None):
 t=clock
 active=speaker==(actor or ('林遥' if female else '守闸人' if old else '沈砾'))
 skin='ffcb9f' if female else 'ebad7e' if not old else 'cb9274'
 hair='382636' if female else '25202a' if not old else 'b6ada0'
 lash='341d27'
 talk=mouth.get(round(voice_time*24),0) if active else 0
 blink=1-.97*max(0,cos(2.38*t+(.83 if female else 2.1)))**48
 push(0,.018,0,(-5 if active else -1)+talk*6+2*sin(t*2.8),X)
 ball(0,0,.006,.237,.279,.246,skin)
 ball(0,-.05,-.028,.194,.168,.189,skin)
 ball(0,-.092,-.046,.143,.085,.134,skin)
 ball(0,.057,.034,.257,.208,.262,hair)
 ball(0,.003,.081,.231,.223,.163,hair)
 ball(0,-.046,-.119,.016,.015,.014,skin)
 rod((0,-.046,-.122),(0,-.013,-.114),.006,skin,.003)
 ball(0,-.081,-.116,.042,.003+.014*talk,.007,'692f31')
 ball(0,-.086-.006*talk,-.115,.028,.003,.008,'e88274')
 for s in (-1,1):
  ball(.111*s,-.032,.008,.037,.058,.041,skin)
  ball(.113*s,.022,.027,.035,.103,.101,hair)
  if female:ball(.12*s,-.061,.005,.016,.021,.016,'ffc35a')
  push(.046*s,-.016,-.104,-s*23)
  scale(.91,.77 if female else .68,.57)
  ball(0,.0,-.001,.066,.042*blink,.016,lash)
  ball(0,-.003,-.005,.061,.035*blink,.017,'fff9e6')
  x=.0025*sin(t*1.5)
  ball(x,0,-.013,.029,.035*blink,.01,'286463' if female else '8e4f25')
  ball(x,0,-.017,.018,.028*blink,.007,'221927')
  if blink>.55:ball(x-.006,.007,-.021,.008,.008,.004,'ffffff')
  rod((s*.033,.011*blink,-.010),(-s*.023,.017*blink,-.012),.004,lash,.002)
  rod((s*.03,.036+.005*talk,.0),(-s*.026,.032-.003*talk,-.012),.003,hair,.006)
  pop()
  if female:
   rod((s*.094,.088,-.059),(s*.106,-.089,-.048),.036,hair,.003)
  if old:
   rod((0,-.067,-.119),(s*.069,-.088,-.093),.014,hair,.005)
   rod((s*.1,-.063,-.021),(s*.023,-.137,-.082),.016,hair,.025)
 for j in range(-4,5):
  x=j*.021
  rod((x*.62,.114,-.041),(x+.024,.041-.029*abs(j)/4,-.119+.041*(j/4)**2),.038,hair,.004)
 if female:
  ball(0,.12,.121,.154,.147,.167,hair)
  for j in range(6):
   rod((0,.118,.139),(.04*sin(6*t+j*.28),-.128-.03*sin(t*5),.225+.015*j),.053,hair,.009)
  rod((0,.1,.135),(0,.084,.16),.061,'ba3d27')
 else:
  cap='e8af41' if old else '293244'
  ball(0,.109,.0,.272,.131,.296,cap)
  ball(0,.072,-.121,.256,.023,.182,cap)
  box(0,.106,-.143,.057,.031,.009,'ffbb62')
 pop()
