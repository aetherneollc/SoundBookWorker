import ctypes as c
from pathlib import Path
from functools import lru_cache
from raster import o,P,W,H
I=c.c_int
o.wglGetProcAddress.restype=P
def fn(n,r,*args):
 return c.WINFUNCTYPE(r,*args)(o.wglGetProcAddress(('gl'+n).encode()))
use=fn('UseProgram',None,I)
active=fn('ActiveTexture',None,I)
mips=fn('GenerateMipmap',None,I)
@lru_cache(None)
def program(text):
 p=fn('CreateProgram',I)()
 sh=fn('CreateShader',I,I)(35632)
 s=c.c_char_p(text.encode())
 fn('ShaderSource',None,I,I,P,P)(sh,1,c.byref(s),None)
 fn('CompileShader',None,I)(sh)
 fn('AttachShader',None,I,I)(p,sh)
 fn('LinkProgram',None,I)(p)
 ok=I()
 fn('GetProgramiv',None,I,I,P)(p,35714,c.byref(ok))
 if not ok.value:
  b=c.create_string_buffer(4096)
  fn('GetShaderInfoLog',None,I,I,P,P)(sh,4096,None,b)
  raise RuntimeError(b.value)
 return p

@lru_cache(None)
def setup():
 p=program(Path(__file__).with_name('film.frag').read_text(encoding='utf-8-sig'))
 use(p)
 ids=(I*2)()
 o.glGenTextures(2,ids)
 for i,name in enumerate([b'picture',b'depthMap']):
  fn('Uniform1i',None,I,I)(fn('GetUniformLocation',I,I,c.c_char_p)(p,name),i)
  o.glBindTexture(3553,ids[i])
  for param in (10242,10243):o.glTexParameteri(3553,param,33071)
  o.glTexParameteri(3553,10241,9728 if i else 9987)
  o.glTexParameteri(3553,10240,9728 if i else 9729)
  o.glTexImage2D(3553,0,33190 if i else 32849,W,H,0,6402 if i else 6407,5125 if i else 5121,None)
 return p,ids

def grade():
 p,ids=setup()
 for i in range(2):
  active(33984+i)
  o.glBindTexture(3553,ids[i])
  o.glCopyTexSubImage2D(3553,0,0,0,0,0,W,H)
  if not i:mips(3553)
 active(33984)
 use(p)
 o.glDisable(2929)
 for mode in [5889,5888]:
  o.glMatrixMode(mode);o.glLoadIdentity()
 o.glRecti(-1,-1,1,1)
 use(0);o.glEnable(2929)

def cast(draw,*args,**kw):
 # Transform world-space light direction into local model space.
 matrix=(c.c_float*16)()
 o.glGetFloatv(2982,matrix)
 from raster import view
 v=view
 sx,sz=[sum(matrix[a+j]*v[j] for j in range(3)) for a in (0,8)]
 flat=(c.c_float*16)(1,0,0,0,sx,.0001,sz,0,0,0,1,0,0,.019,0,1)
 o.glPushMatrix();o.glMultMatrixf(flat)
 use(program('#version 330 compatibility\nvoid main(){gl_FragColor=vec4(.171,.155,.202,1.);}'))
 draw(*args,**kw)
 use(0);o.glPopMatrix()
