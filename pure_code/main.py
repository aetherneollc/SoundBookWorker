"""SoundBookWorker procedural short-film renderer (Windows OpenGL)."""
import argparse,json,subprocess,tempfile
from pathlib import Path
from PIL import Image,ImageFont,ImageDraw
import imageio_ffmpeg
from sound import score

HERE=Path(__file__).resolve().parent
CAM='wide face back radio ship high rescue dark two end'.split()
FX='bell off knock static horn low alarm pulse rope engine warm'.split()
FPS=24

def load(path):
    rows=json.loads(path.read_text(encoding='utf-8-sig'))
    return validate(rows)

def validate(rows):
    if not isinstance(rows,list) or not 1<=len(rows)<=240:
        raise ValueError('empty storyboard')
    for i,r in enumerate(rows):
        if not (isinstance(r,list) and len(r)==10 and type(r[0]) is int and 1<=r[0]<=30
                and r[1] in CAM and all(isinstance(v,str) for v in r[2:4])
                and len(r[2])<=12 and len(r[3])<=32 and all(type(v) in (int,float) and 0<=v<=1 for v in r[4:9])
                and r[9] in FX):
            raise ValueError(f'Invalid shot {i+1}: {r}')
    return rows

def ease(k):
    k=min(1,max(0,k))
    return k*k*(3-2*k)

def state(rows,i,k):
    r=rows[i]
    prev=rows[max(i-1,0)]
    def tween(n,speed):
        return prev[n]+(r[n]-prev[n])*ease(k*speed)
    power=tween(4,1.6 if r[9]=='off' else 3)
    save=(.02 if r[5] else .02+.98*ease(k)) if r[1]=='rescue' else 0
    return CAM.index(r[1]),k,power,r[5],tween(6,1),tween(7,1),tween(8,1),save,float(any(q[9]=="rope" for q in rows[:i])),(i%3)-1

def render(rows,out,title,preview,scene=None,location='北 海    /    07 号 灯 塔'):
    if scene is None:
        from gpu import frame,W,H
    else:
        W,H=1280,720
    font=lambda n:ImageFont.truetype('C:/Windows/Fonts/msyhbd.ttc',n)
    small,medium,big=map(font,[23,32,58])
    total=sum(r[0] for r in rows)
    out.parent.mkdir(exist_ok=True,parents=True)
    with tempfile.TemporaryDirectory(dir=out.parent) as temp:
        folder=Path(temp)
        if preview:
            sheet=Image.new('RGB',(1280,180*((len(rows)+3)//4)))
        else:
            score(rows,folder)
            from reuse import Clips
            from sound import mouth
            clips=Clips(folder)
        t0=0
        black=Image.new('RGB',(W,H))
        try:
            for i,r in enumerate(rows):
                print(f'{i+1}/{len(rows)} {t0}s {r[1]}',flush=True)
                n=r[0]*FPS
                if not preview:
                    signature=dict(row=r,first=location if not i else None,last=title if i==len(rows)-1 else None,
                        start=0 if getattr(scene,'local_clock',False) else t0,scene=scene.cache_state(i) if hasattr(scene,'cache_state') else None,
                        previous=rows[i-1][4:] if i and scene is None else None,
                        rescue=any(a[9]=='rope' for a in rows[:i]),
                        lips=[mouth.get(t0*FPS+j) for j in range(n)])
                    if clips.start(signature):
                        t0+=r[0]
                        continue
                for j in ([n//3] if preview else range(n)):
                    x=j/FPS
                    t=t0+x
                    im=scene(t,i,j/n) if scene else frame(t,*state(rows,i,j/n))
                    draw=ImageDraw.Draw(im,'RGBA')
                    def label(p,msg,style,color='white'):
                        draw.text(p,msg,font=style,fill=color,stroke_width=2,stroke_fill=(3,10,25,205),anchor='mm')
                    if r[3] and .23<x<r[0]-.13:
                        label((640,604),r[2],small,'#ffce84')
                        label((640,651),r[3],medium)
                    if i==0:label((200,85),location,small)
                    if i==len(rows)-1 and x>1:
                        if r[1]=='credits':
                            im=Image.blend(im,black,.67*ease(x-1))
                            draw=ImageDraw.Draw(im,'RGBA')
                            if x>1.63:
                                label((640,342),title,big)
                                label((640,412),'第 一 章     /     完',small,'#ffce84')
                        else:label((640,124),title,big)
                    if t<1 or total-t<1.3:
                        im=Image.blend(black,im,min(t,(total-t)/1.3))
                    if preview:sheet.paste(im.resize((320,180)),(i%4*320,i//4*180))
                    else:clips.proc.stdin.write(im.tobytes())
                if not preview:clips.close(True)
                t0+=r[0]
        finally:
            if not preview:
                clips.close(False)
        if preview:sheet.save(out.with_suffix('.jpg'),quality=94)
        else:clips.mux(out)

if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('--story',type=Path,default=HERE/'story.json')
    p.add_argument('--title',default='第三次闪光')
    p.add_argument('--out',type=Path,default=HERE/'output'/'ThirdFlash.mp4')
    p.add_argument('--preview',action='store_true')
    a=p.parse_args()
    if a.out.suffix.lower()!='.mp4':p.error('--out requires an mp4 path')
    render(load(a.story),a.out.resolve(),a.title,a.preview)
