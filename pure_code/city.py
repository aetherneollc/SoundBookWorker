from signage import prepare,storefront,sign as lettering
from cast3d import *
import random
@lru_cache(None)
def block(index):
 prepare(index)
 rng=random.Random(index)
 i=list_start()
 box(0,-.08,0,24,.16,16,'655963')
 for x in (-5.3,5.3,-2,2):
  box(x,.007,0,.101,.01,15.88,gold if abs(x)<4 else chalk)
 for z in range(-6,8,4):box(0,.009,z,.127,.012,2.1,chalk)
 for n in range(29):
  box(rng.uniform(-5,5),.014,rng.uniform(-8,8),rng.uniform(.026,.092),.008,rng.random()*.92,'493e48')
 for a in (-1,1):
  for offset in (0,.12,.36):
   box(a*(4.93-offset),.014,0,.28,.003,15.99,'544651')
 for j in range(5):
  x=rng.uniform(-5,5); z=rng.uniform(-7,7)
  for n in range(6):
   push(x,.015,z,rng.uniform(-66,66))
   box(0,0,0,.024,.009,.47,'413841');pop()
   x+=rng.uniform(-.254,.254);z+=.271
 for sign in (-1,1):
  push()
  scale(sign,1,1)
  box(7,.124,0,2.97,.248,16,'97847b')
  for j in range(-8,8):box(5.55,.136,j,.18,.265,.94,ink if j%2 else gold)
  for z in (-4,4):
   h=rng.choice([3,4,6,8,11])
   mat=rng.choice(['a76d52','867983','b39274','657084','695e66'])
   box(11.2,h*1.56,z,6.17,3.12*h,7.89,mat)
   box(8,1.45,z,.35,2.59,6.95,ink)
   for k in range(1,h):
    y=3.12*k
    box(8.02,y,z,.443,.215,7.998,'503e42')
    for j in range(3):
     zz=z-2.45+j*2.46
     box(8.06,y+1.29,zz,.23,1.76,1.56,rng.choice([ink,'352f3e','504251','374354','d68f58']))
     box(7.958,y+1.29,zz,.267,1.794,.058,mat)
     box(7.914,y+.42,zz,.445,.12,1.78,mat)
   if h==3:
    for v in range(4):
     box(8.46,9.6+v*.21,z+v*.8,.92,.71,1.15,'665462')
     rod((8.47,9.52,z-2+v*.33),(8.2,10.5+.48*v,z-2.3+v*.33),.046,ink)
   if h in (4,8):
    for level in range(1,h):
     box(7.76,3.12*level+1,z,.47,.71,1.23,'928177')
     rod((7.53,3.12*level+1,z),(7.48,3.12*level+1,z),.27,ink)
    rod((7.62,3,z-3),(7.62,h*3.12,z-3),.092,'674437')
   box(7.52,2.915,z,1.61,.144,7.86,mat)
   for k in (-1,1):box(7.744,1.44,z+3.3*k,.54,2.88,.46,mat)
   if h>=5:
    for level in range(2,h,3):
     box(7.78,3.12*level+.14,z,.86,.13,4.74,ink)
     box(7.38,3.12*level+.89,z,.071,.08,4.74,ink)
     for a in range(11):box(7.38,3.12*level+.51,z-2.3+.46*a,.041,.77,.04,ink)
   if h<5:box(9.16,3.12*h+.10,z,2.65,.2,7.92,ink)
   rod((10,h*3.12,z),(10,h*3.12+3.34,z),.059,ink)
  rod((5.93,0,0),(5.93,5.81,0),.083,ink)
  rod((5.93,5.81,0),(4.36,6.08,0),.061,ink)
  box(4.38,6.03,0,.86,.146,.348,chalk)
  for j in range(10):
   x=5.93;y=5.52
   rod((x,y-.75*sin(j*pi/10),-8+j*1.6),(x,y-.75*sin((j+1)*pi/10),-6.4+j*1.6),.026,ink,sides=5)
  for j in range(8):
   box(5.27,.34,-7+j*2,.355,.681,1.95,'846b61')
   box(5.075,.472,-7+j*2,.042,.112,.4,fire)
  for j in range(6):
   push(rng.uniform(4.3,5.3),.14,rng.uniform(-8,8),rng.uniform(-34,34),X)
   box(0,0,0,.46,rng.uniform(.24,.68),rng.uniform(.22,1.1),'936853')
   pop()
  for j in range(13):
   x=rng.uniform(4.23,5.01)
   ball(x,.056,rng.uniform(-8,8),.3,.217,.48,'664843')
  pop()
  for j,z in enumerate((-4,4)):storefront(index,sign,j,z)
 o.glEndList()
 return i

def street(d):
 for j in range(-5,6):
  push(0,0,d%16+16*j);o.glCallList(block(floor(d/16)-j));pop()
def gate(height):
 for s in (-1,1):
  box(4.86*s,3.61,0,4.97,7.23,1.59,'57494a')
  box(2.52*s,2.76,0,.272,5.52,1.94,ink)
  for k in range(4):box(2.53*s,1.15+k*1.17,1,.21,.52,.06,fire)
 box(0,.022,0,10.34,.009,1.02,'39303a')
 box(0,6.32,0,7,2.18,1.68,ink)
 lettering(0,6.64,.861,4.94,1.08,'西巷  /  维修通道','','6b2a20')
 lettering(3.93,2.82,.819,1.65,.91,'限高','2.4 m','174768','door')
 box(0,5.96,.882,3.88,.163,.117,fire)
 push(0,height,0)
 for j in range(13):
  box(0,.203+j*.4,0,4.98,.397,.44,'484458' if j%2 else '675758')
 for j in range(-5,6):box(.438*j,.21,.253,.294,.335,.055,gold if j%2 else ink)
 pop()
def cockpit(t,speed):
 # driver eyes at x=-.42
 box(0,.84,-1.05,2.1,.572,.79,ink)
 box(0,1.947,-.87,2.34,.218,1.24,ink)
 for s in [-1,1]:
  box(1.01*s,.819,-.35,.146,.592,1.5,ink)
  box(.99*s,1.062,-.335,.139,.103,1.53,steel)
  box(1.01*s,1.91,-.336,.126,.252,1.52,ink)
  box(1.17*s,1.258,-.671,.337,.169,.102,ink)
  box(1.17*s,1.258,-.613,.31,.141,.023,steel)
  box(1.17*s,1.23,-.599,.296,.054,.01,boot)
 for s in (-1,1):
  rod((s*.959,.95,-.62),(s*.871,1.94,-.89),.065,ink)
 box(.03,1.774,-.799,.034,.196,.031,ink)
 box(.03,1.641,-.791,.341,.11,.045,ink)
 box(.03,1.774,-.799,.034,.196,.031,ink)
 box(.03,1.641,-.766,.313,.081,.011,steel)
 o.glDisable(2896);o.glEnable(3553)
 o.glBindTexture(3553,mirror_id());rgb(1,1,1)
 o.glBegin(7)
 for a,b in [(0,0),(1,0),(1,1),(0,1)]:
  o.glTexCoord2i(1-a,b);vertex(.03+.31*(a-.5),1.641+.08*(b-.5),-.756)
 o.glEnd()
 o.glDisable(3553);o.glEnable(2896)
 push(-.42,1.132,-.68,-13,X)
 for x in (-.113,.113):
  rod((x,0,.0),(x,0,.018),.105,'070f19',sides=32)
  for j in range(17):
   a=-2.3+4.6*j/16
   ball(x+.086*sin(a),.086*cos(a),.02,.008,.011,.009,blue if j<14 else fire)
  a=speed*.089-.61+.06*sin(t*8)
  rod((x,0,.025),(x+.071*sin(a),.071*cos(a),.025),.004,fire)
 pop()
 box(.043,1.014,-.641,.223,.135,.032,'0d2738')
 for j in range(4):box(-.024+j*.049,1.025,-.62,.033,.056,.021,blue)
 push(-.42,1.092,-.477,-18,X)
 rotate(9*sin(t*1.64)+2*sin(t*6),0,0,1)
 for j in range(44):
  a=j*pi/22;b=a+pi/22
  rod((.209*cos(a),.209*sin(a),0),(.209*cos(b),.209*sin(b),0),.018,'231d29')
 for a in (0,180,270):
  push(0,0,0,a,Z);box(.116,0,.0,.151,.037,.026,steel);pop()
 ball(0,0,0,.174,.145,.081,ink)
 box(0,0,.044,.052,.012,.009,gold)
 box(0,.21,.0,.022,.036,.038,gold)
 for s in (-1,1):
  rod((s*.31,-.31,.293),(s*.214,.008,.05),.074,'347689',.049)
  ball(.206*s,.042,.014,.088,.115,.079,boot)
  for j in range(4):
   ball(.194*s,.013+j*.021,.035,.062,.022,.032,'47313a')
  rod((s*.203,.061,.043),(s*.167,.085,.022),.017,boot)
 pop()
def pump(t,k,loaded=True):
 box(0,1,0,1.37,2,.78,'3e6574')
 lettering(0,.391,.407,.985,.246,'净水设备  07','','143a42')
 for a in (-1,1):
  for b in range(6):box(a*.474,.89+.044*b,.403,.183,.024,.024,ink)
 box(0,1.57,.394,1.19,.556,.046,ink)
 for j in range(7):
  box(-.45+.15*j,1.574,.43,.094,.211,.042,blue if j<k*7 else fire)
 box(0,.94,.424,.684,.447,.118,ink)
 if loaded:
  push(0,.94,.842-.32*min(k*3,1));crate();pop()
 rod((.64,1.26,0),(1.28,1.26,0),.093,steel)
 rod((1.28,1.26,0),(1.28,1.05,0),.097,steel)
 rod((1.28,.0,0),(1.28,.48,0),.295,steel,.365)
 if k>.47:
  rod((1.28,1.05,0),(1.28,.482,0),.045,blue,.021)
  ball(1.28,.48,0,.66,.039,.66,blue)
  for j in range(17):
   a=j*2.4;u=(j*.71+t*2.4)%1
   ball(1.28+u*.27*cos(a),.48+.59*u*(1-u),.26*u*sin(a),.029,.041,.029,chalk)

@lru_cache(None)
def mirror_id():
 tex=c.c_uint()
 o.glGenTextures(1,c.byref(tex))
 o.glBindTexture(3553,tex)
 for param in (10240,10241):o.glTexParameteri(3553,param,9729)
 o.glTexImage2D(3553,0,32849,384,100,0,6407,5121,None)
 return tex.value

def rear_view(t,d,offset,gap):
 o.glViewport(0,0,384,216)
 camera((0,1.51,2.45),(.42*offset,1.08,gap),33)
 street(d)
 push(offset,0,gap);truck(t,d-gap,True);pop()
 o.glBindTexture(3553,mirror_id())
 o.glCopyTexSubImage2D(3553,0,0,0,0,58,384,100)
 o.glViewport(0,0,W,H)
