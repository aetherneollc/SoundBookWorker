"""Typeset signs in world space. Artwork, wear and lettering generated at runtime."""
from raster import *
from PIL import ImageDraw,ImageFont
import numpy as np
import random
shops=[
 ('永盛五金','工具   ·   水暖   ·   电料'),('春和堂药房','药品供应点'),('长风汽修','钣金   /   轮胎   /   电瓶'),
 ('北城粮店','凭票限购'),('红星照相馆','证件照   ·   冲印'),('老马面馆','面食   ·   水饺'),
 ('曙光书店','旧书回收'),('大成车行','修车   ·   补胎'),('惠民超市','日用百货'),('平安诊所','急救站'),
 ('东桥旅社','住宿登记'),('胜利电器','维修服务'),('大众理发','营业时间 08—19'),('建材仓库','非请勿入'),
 ('利民修配','电机   ·   水泵'),('粮油供应站','临时配给点'),('振华印务','打字   ·   复印'),
 ('新生杂货铺','日用百货'),('南街邮局','邮政储蓄'),('城西客运站','暂停发车')]
styles=['792c23','155454','343a52','93502c','603240','2c443f']
@lru_cache(None)
def font(n):
 return ImageFont.truetype('C:/Windows/Fonts/msyhbd.ttc',n)

@lru_cache(None)
def texture(title,sub,bg,kind):
 w,h={'door':(256,192),'blade':(128,512),'paper':(192,256),'plate':(384,96),'shop':(768,192)}[kind]
 fg='#fff2cf' if kind!='paper' else '#552a21'
 im=Image.new('RGB',(w,h),'#'+bg)
 draw=ImageDraw.Draw(im)
 draw.rounded_rectangle((5,5,w-6,h-6),9,outline=fg,width=3)
 def label(y,text,size):
  f=font(size)
  if f.getlength(text)>w-22:f=font(max(9,int(size*(w-22)/f.getlength(text))))
  draw.text((w//2,y),text,font=f,anchor='mm',fill=fg)
 if kind=='door':
  label(39,title,39)
  draw.line((12,71,w-12,71),fill=fg,width=3)
  label(120,sub,93)
 elif kind=='blade':
  for j,ch in enumerate(title):label(12+(h-24)*(j+.5)/len(title),ch,86)
 elif kind=='paper':
  label(52,title,62)
  label(135,sub,36)
  for j in range(3):draw.line((28,179+j*14,153-j*9,179+j*14),fill=fg,width=3)
 elif kind=='plate':label(44,title,61)
 else:
  label(69 if sub else 89,title,99)
  if sub:label(148,sub,32)
 seed=sum(ord(x) for x in title)
 rng=np.random.default_rng(seed)
 a=np.asarray(im).astype(float)
 a*=rng.uniform(.86,1.06,(1,w,1))
 a*=np.linspace(.81,1.04,h)[:,None,None]
 a+=rng.normal(0,6,(h,w,1))
 data=np.clip(a,0,255).astype('uint8')[::-1].tobytes()
 tid=c.c_uint()
 o.glGenTextures(1,c.byref(tid));o.glBindTexture(3553,tid)
 o.glTexParameteri(3553,10241,9987);o.glTexParameteri(3553,10240,9729)
 glu.gluBuild2DMipmaps(3553,3,w,h,6407,5121,data)
 o.glBindTexture(3553,0)
 return tid.value

def sign(x,y,z,w,h,title,sub='',bg='164c85',kind='plate',yaw=0):
 tid=texture(title,sub,bg,kind)
 push(x,y,z,yaw)
 scale(w,h,1)
 o.glDisable(2896);o.glEnable(3553)
 o.glBindTexture(3553,tid);rgb(1,1,1)
 o.glBegin(7)
 for a,b in [(0,0),(1,0),(1,1),(0,1)]:
  o.glTexCoord2i(a,b);vertex(a-.5,b-.5,0)
 o.glEnd()
 o.glDisable(3553);o.glEnable(2896);pop()

def shop_info(index,s,j):
 number=4*(index+6)+2*(1-j)+(s==1)
 n=(number*7+index*4)%len(shops)
 title,sub=shops[n]
 if number>=40:
  prefix=['新桥','民生','西关','河西','桥头','北门','泰安','东兴','光明','远达','华阳','开元','万通','永安','友谊','青松','西城']
  title=prefix[(number//4+n)%len(prefix)]+title[-2:]
 return title,sub,styles[(n+index)%6],str(number+1)

def prepare(index):
 # Build all textures before starting OpenGL display lists.
 for s in (-1,1):
  for j in (0,1):
   title,sub,bg,num=shop_info(index,s,j)
   texture(title,sub,bg,'shop')
   texture('东平路',num,'115895','door')
   texture(title[-2:],'',bg,'blade')
 texture('通告','暂停营业','dac18f','paper')
 texture('限水','凭票取水','ecd29b','paper')

def storefront(index,s,j,z):
 title,sub,bg,num=shop_info(index,s,j)
 # Local +Z faces road. No negative scaling of type.
 push(s*7.81,0,z,-90*s)
 box(0,3.81,.78,6.67,1.51,.32,'312835')
 sign(0,3.81,.951,6.49,1.39,title,sub,bg,'shop')
 box(0,2.797,.59,6.43,.155,1.41,bg)
 for a in range(20 if int(num)%3 else 0):
  box(-3.046+a*.32,2.662,1.28,.319,.21,.047,bg if a%2 else 'd5b583')
 box(-1.98,1.45,.035,1.39,2.39,.11,'73564b')
 box(-1.98,1.63,.112,1.12,1.51,.055,'27303b')
 for a in range(-2,3):box(-1.98+a*.21,1.63,.153,.031,1.51,.017,'816252')
 box(-1.98,.655,.113,1.11,.53,.041,'463238')
 box(-1.483,1.29,.18,.054,.281,.071,'eeac56')
 box(-.87,1.44,.02,.76,2.417,.24,'968073')
 sign(-.87,2.06,.162,.69,.52,'东平路',num,'115895','door')
 if int(num)%3:sign(-.87,1.33,.166,.42,.557,'通告','暂停营业','dac18f','paper')
 else:sign(-.87,1.33,.166,.42,.557,'限水','凭票取水','ecd29b','paper')
 if int(num)%2:
  for a in range(14):
   box(1.27,.34+a*.166,.065,3.39,.159,.095,'59606b' if a%3 else '555664')
  for a in (-1,1):
   push(1.24,1.44,.164,a*22,Z)
   box(0,0,0,3.61,.164,.061,'865234')
   pop()
 else:
  for a in range(3):
   box(.163+a*1.1,1.63,.075,1.02,1.55,.062,'35384a')
   box(.163+a*1.1,2.1,.119,.998,.182,.04,'5a5865')
  box(1.29,.753,.151,3.44,.15,.33,'986240')
 if int(num)%4==1:
  for start in (-2.83,2.83):
   rod((start,2.2,.22),(start,2.77,1.18),.037,'35271d',sides=14)
 if j==0:
  box(2.79,4.16,1.33,.14,2.264,.825,'382832')
  sign(2.878,4.16,1.33,.788,2.18,title[-2:],'',bg,'blade',90)
  sign(2.702,4.16,1.33,.788,2.18,title[-2:],'',bg,'blade',-90)
 pop()

