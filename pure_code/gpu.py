from pathlib import Path
import ctypes as c,struct,sys
from PIL import Image
u,g,o=c.windll.user32,c.windll.gdi32,c.windll.opengl32
P,I,F=c.c_void_p,c.c_int,c.c_float
u.CreateWindowExW.restype=u.GetDC.restype=o.wglCreateContext.restype=o.wglGetProcAddress.restype=P
W,H=1280,720
win=P(u.CreateWindowExW(0,'STATIC','film',0x80000000,0,0,W,H,None,None,None,None))
dc=P(u.GetDC(win))
fmt=struct.pack('<HHIBB30x',40,1,36,0,32)
assert g.SetPixelFormat(dc,g.ChoosePixelFormat(dc,fmt),fmt)
assert o.wglMakeCurrent(dc,P(o.wglCreateContext(dc)))
o.glGetString.restype=c.c_char_p
print(o.glGetString(7937),flush=True)
def gl(n,r,*args):return c.WINFUNCTYPE(r,*args)(o.wglGetProcAddress(('gl'+n).encode()))
p=gl('CreateProgram',I)()
s=gl('CreateShader',I,I)(35632)
src=c.c_char_p(Path(__file__).with_name('stage.frag').read_text(encoding='utf-8-sig').encode())
gl('ShaderSource',None,I,I,P,P)(s,1,c.byref(src),None)
gl('CompileShader',None,I)(s)
log=c.create_string_buffer(4096)
gl('GetShaderInfoLog',None,I,I,P,P)(s,4096,None,log)
if log.value:print(log.value)
gl('AttachShader',None,I,I)(p,s)
gl('LinkProgram',None,I)(p)
gl('UseProgram',None,I)(p)
loc=gl('GetUniformLocation',I,I,c.c_char_p)(p,b't')
assert loc>=0
uniform=gl('Uniform1f',None,I,F)
buf=c.create_string_buffer(W*H*3)
o.glViewport(0,0,W,H)
names='shot phase level flash nearby dawn rain save home variation'.split()
locations=[gl('GetUniformLocation',I,I,c.c_char_p)(p,b.encode()) for b in names]
def frame(t,*values):
 for l,v in zip(locations,values,strict=True):uniform(l,v)
 uniform(loc,t)
 o.glRecti(-1,-1,1,1)
 o.glReadPixels(0,0,W,H,6407,5121,buf)
 return Image.frombytes('RGB',(W,H),buf.raw,'raw','RGB',0,-1)
