"""Windows compatibility OpenGL, meters, Y up, -Z forward."""
import ctypes as c,struct
from math import *
from functools import lru_cache
from PIL import Image
P,F,D=c.c_void_p,c.c_float,c.c_double
u,g,o,glu=c.windll.user32,c.windll.gdi32,c.windll.opengl32,c.windll.glu32
W,H=1280,720
u.CreateWindowExW.restype=u.GetDC.restype=o.wglCreateContext.restype=glu.gluNewQuadric.restype=P
window=P(u.CreateWindowExW(0,'STATIC','city',0x80000000,0,0,W,H,None,None,None,None))
dc=P(u.GetDC(window))
fmt=bytearray(struct.pack('<HHIBB30x',40,1,36,0,32))
fmt[23]=24
fmt=bytes(fmt)
assert g.SetPixelFormat(dc,g.ChoosePixelFormat(dc,fmt),fmt)
assert o.wglMakeCurrent(dc,P(o.wglCreateContext(dc)))
o.glGetString.restype=c.c_char_p
print(o.glGetString(7937))
quad=P(glu.gluNewQuadric())
def floats(name,n):
 f=getattr(o,name)
 f.argtypes=[F]*n
 f.restype=None
 return f
move=floats('glTranslatef',3)
rotate=floats('glRotatef',4)
scale=floats('glScalef',3)
rgb=floats('glColor3f',3)
rgba=floats('glColor4f',4)
normal=floats('glNormal3f',3)
vertex=floats('glVertex3f',3)
pop=o.glPopMatrix
def push(x=0,y=0,z=0,angle=0,axis=(0,1,0)):
 o.glPushMatrix()
 move(x,y,z)
 if angle:rotate(angle,*axis)
X=(1,0,0)
Z=(0,0,1)
@lru_cache(None)
def col(h):
 return tuple(int(h[i:i+2],16)/255 for i in (0,2,4))
def col4(h,a=1.0):return (*col(h),a)
def color(h):rgb(*col(h))
def blend(additive=False):
 o.glEnable(3042)
 o.glBlendFunc(770,1 if additive else 771)
 o.glDepthMask(0)
def end_blend():
 o.glDepthMask(1)
 o.glDisable(3042)
 rgb(1,1,1)
def list_start():
 i=o.glGenLists(1)
 o.glNewList(i,4864)
 return i
cube=list_start()
o.glBegin(7)
for axis in range(3):
 for sign in (-1,1):
  v=[0]*3;v[axis]=sign
  normal(*v)
  for a,b in [(-1,-1),(1,-1),(1,1),(-1,1)]:
   v[(axis+1)%3]=a;v[(axis+2)%3]=b
   vertex(*[n*.5 for n in v])
o.glEnd()
o.glEndList()
sphere=list_start()
glu.gluSphere(quad,D(.5),20,12)
o.glEndList()
def box(x,y,z,w,h,d,mat,mesh=cube):
 push(x,y,z);scale(w,h,d);color(mat);o.glCallList(mesh);pop()
def ball(*args):box(*args,sphere)
def ball_a(x,y,z,w,h,d,mat,a):
 push(x,y,z);scale(w,h,d);rgba(*col4(mat,a));o.glCallList(sphere);pop()
@lru_cache(None)
def tube(ratio,sides):
 i=list_start()
 glu.gluCylinder(quad,D(1),D(ratio),D(1),sides,1)
 glu.gluDisk(quad,D(0),D(1),sides,1)
 push(0,0,1)
 glu.gluDisk(quad,D(0),D(ratio),sides,1)
 pop()
 o.glEndList()
 return i
for sides in (5,14,28,32):tube(1,sides)
def _rod_geom(a,b,r,r2,sides):
 x,y,z=[n-m for m,n in zip(a,b)]
 length=hypot(x,y,z)
 if length<1e-5:return
 push(*a)
 if abs(x)+abs(y)>.00001:rotate(degrees(acos(z/length)),-y,x,0)
 elif z<0:rotate(180,0,1,0)
 scale(r,r,length);o.glCallList(tube(round((r2 or r)/r,3),sides));pop()
def rod(a,b,r,mat,r2=None,sides=14):
 color(mat);_rod_geom(a,b,r,r2,sides)
def rod_a(a,b,r,mat,alpha,r2=None,sides=14):
 rgba(*col4(mat,alpha));_rod_geom(a,b,r,r2,sides)
def shadow(x,z,w,d):
 blend(False)
 ball_a(x,.005,z,w*1.35,.01,d*1.35,'1d1c27',.16)
 ball_a(x,.007,z,w,.012,d,'15141f',.38)
 end_blend()
def vec(*values):return (F*4)(*values)
for flag in (2929,2977,2896,16384,2903,2912):o.glEnable(flag)
o.glViewport(0,0,W,H)
o.glLightfv(16384,4609,vec(1.03,.84,.64,1))
o.glLightModelfv(2899,vec(.42,.47,.59,1))
o.glFogi(2917,9729)
o.glFogf(2915,F(3))
o.glFogf(2916,F(76))
o.glFogfv(2918,vec(.98,.68,.47,1))
o.glClearColor(F(.98),F(.68),F(.47),F(1))
buf=c.create_string_buffer(W*H*3)
view=[0]*3
def camera(eye,target,fov=42):
 o.glClear(16640)
 o.glMatrixMode(5889);o.glLoadIdentity()
 glu.gluPerspective(*map(D,[fov,W/H,.024,180]))
 o.glMatrixMode(5888);o.glLoadIdentity()
 glu.gluLookAt(*map(D,[*eye,*target,0,1,0]))
 o.glLightfv(16384,4611,vec(-.72,.76,-.45,0))
 m=(F*16)()
 o.glGetFloatv(2982,m)
 view[:]=[.89*m[i]+.59*m[i+8] for i in range(3)]
 # Gradient sky at infinity
 for a in (2896,2912,2929):o.glDisable(a)
 push(*eye)
 o.glCallList(sky_mesh())
 pop()
 for a in (2896,2912,2929):o.glEnable(a)
@lru_cache(None)
def sky_mesh():
 i=list_start()
 o.glBegin(7)
 prev=-80;last='ffc382'
 for h,mat in [(-50,'f8b471'),(0,'ffbe82'),(11,'ed936b'),(38,'595675'),(94,'1f354e'),(390,'1f354e')]:
  color(mat)
  for j in range(65):
   a=j*pi/32
   for angle,y,tint in [(a,prev,last),(a+.098175,prev,last),(a+.098175,h,mat),(a,h,mat)]:
    color(tint);vertex(90*cos(angle),y,90*sin(angle))
  prev=h;last=mat
 o.glEnd();o.glEndList()
 return i
def finish():
 from lighting import grade
 grade()
 o.glReadPixels(0,0,W,H,6407,5121,buf)
 return Image.frombytes('RGB',(W,H),buf.raw,'raw','RGB',0,-1)
