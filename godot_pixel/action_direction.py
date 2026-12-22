"""Event-based action inserts for the offline pixel director, in seconds."""
import math
import re
from functools import lru_cache
from pathlib import Path
import numpy as np
from PIL import Image, ImageDraw, ImageOps

LIB=Path(__file__).resolve().parent/"library"
HERO=LIB/"characters/apoc_survivor_v3"
DEPOT="iso_wasteland_stronghold"


def affirmative(text,pattern):
    # Limit negation to the current clause, so a later change of plan is allowed.
    for clause in re.split(r"[，。、；！？,;!?\n]",text):
        for match in re.finditer(pattern,clause):
            if not re.search(r"(?:没有|没能|没|不再|不|未|别|禁止|放弃|拒绝|无法|停止|取消|无意|无需|并非).{0,5}$",clause[:match.start()]):
                return True
    return False


def schedule(stage,brief):
    if not any(c["char_id"]=="apoc_survivor_v3" for c in stage["cast"].values()):
        return []
    fps=stage["fps"]
    events=[]
    if affirmative(brief,"尸潮|丧尸|感染者|活尸") and affirmative(brief,"突围|追赶|围城|冲出|扑来|撞开"):
        events.append((0,"escape",round(3.5*fps)))
    if affirmative(brief,"驾车|开车|驱车|驾驶|开着越野车|开越野车|坐上越野车"):
        q=next((s for s in stage["shots"] if s["scene_id"]==DEPOT and not s["actors"]),None)
        if q:
            boundary=q["end_frame"]
            if not any(c["start_frame"]<boundary<c["end_frame"] for c in stage["captions"]):
                events.append((boundary,"drive",round(5*fps)))
    return events


@lru_cache(32)
def art(name):
    return Image.open(LIB/name).convert("RGBA")


def road_center(z,t):
    return 138+21*math.sin(t*1.44)+34*math.sin(t*1.44+z*.025)*min(1,z/58)


@lru_cache(1)
def horizon():
    return art("scenes/desert_grand_highway/bg.png").crop((0,22,640,245)).resize((430,62),Image.Resampling.LANCZOS).convert("RGB")


def cockpit(t):
    bend=math.sin(t*1.44)
    travel=t*19+2.4*t*t
    im=Image.new("RGB",(320,180),"#ab6d48")
    d=ImageDraw.Draw(im)
    sky=horizon()
    im.paste(sky,(-53+round(26*bend),0))
    for y in range(62,115):
        z=210/(y-61)
        scale=160/z
        center=road_center(z,t)-24/z
        def stripe(a,b,color):
            d.line((round(center+a*scale),y,round(center+b*scale),y),fill=color)
        for side in (-1,1):
            for i in range(9):
                v=(int((z+travel)*1.1)*513+i*71)%113
                edge=side*(4.45+v*.13)
                stripe(edge,edge+.12+(v%4)*.12,"#92583d" if v%2 else "#c58756")
        stripe(-4.4,4.4,"#72513b")
        stripe(-3.8,3.8,("#484047","#51474a","#4b4346")[int((z+travel)*2)%3])
        for x in (-3.58,3.48):
            stripe(x,x+.085,"#c8b492")
        if (z+travel)%8<3.6:
            stripe(-.05,.05,"#f8be54")
    for k in range(14,-1,-1):
        z=7*k+7-travel%7
        if z<1:continue
        for side in (-1,1):
            x=round(road_center(z,t)+side*740/z)
            y=round(61+210/z)
            h=round(185/z)
            if not 0<=x<=319:continue
            w=max(1,h//7)
            d.rectangle((x,y-h,x+w,y),fill="#483737")
            d.rectangle((x,y-h,x+w,y-h+h//4),fill="#ffda9a")
    van=art("vehicles/traffic/van_rear.png")
    z=34-4.4*t+3*math.cos(1.8*t)
    w=round(368/z)
    car=van.resize((w,round(w*.77)),Image.Resampling.NEAREST)
    im.paste(car,(round(road_center(z,t)+215/z-w/2),round(61+210/z)-car.height),car)
    pack="vehicles/wasteland_suv/"
    dashboard=art(pack+"cockpit.png")
    for x,y,w,h in ((178,30,54,16),(0,81,19,45)):
        view=sky.crop((125,16,315,62)).resize((w,h))
        back=ImageDraw.Draw(view)
        for py in range(h//2,h):
            dist=py-h//2
            cx=w*.5-bend*dist*.35+(w*.75 if x==0 else 0)
            back.line((0,py,w,py),fill="#aa724d")
            back.line((cx-dist*2,py,cx+dist*2,py),fill="#52464a")
            if dist and int(travel+38/dist)%7<3:
                back.point((round(cx),py),fill="#e6c38a")
        im.paste(view,(x,y))
    im.paste(dashboard,(0,0),dashboard)
    wheel=art(pack+"wheel_hands_rot_sheet.png")
    idx=round(2+1.85*math.sin(t*1.44+.55))
    cell=wheel.crop((idx*248,0,(idx+1)*248,160))
    im.paste(cell,(-14,48),cell)
    return Image.blend(im,Image.new("RGB",im.size,"#6a311f"),.085)


@lru_cache(90)
def runner(index,flip,infected):
    from offline_preview import sprite
    im,fx,fy=sprite(HERO,"run","side",index,flip)
    if infected:
        tint=ImageOps.colorize(im.convert("L"),"#211b25","#c1c593",mid="#654141")
        tint.putalpha(im.getchannel("A"))
        im=tint
    return im,fx,fy


def escape(t):
    # Contact pauses the world clock for three frames, then both bodies separate.
    clock=t-min(.125,max(0,t-1.25))
    hit=max(0,clock-1.25)
    x=85+80*clock-min(15,hit*50)
    left=round(max(0,x-119))
    im=art("scenes/apoc_highway_outpost/bg.png").crop((left,140,left+320,320)).convert("RGB")
    bodies=[]
    for i in range(11):
        y=137+i*3
        px=x-62-(i*37%101)+clock*(i%3+2)
        bodies.append((y,px,False,True,i))
    target=299-78*min(1.25,clock)+min(161,hit*255)
    if hit<1.5:
        bodies.append((151,target,True,True,2))
    bodies.append((157,x,False,False,0))
    for y,px,flip,infected,phase in sorted(bodies):
        if px-left < -55:continue
        im2,fx,fy=runner(int(clock*24+phase*7)%20,flip,infected)
        if flip and hit>0:
            angle=-min(87,hit*165)
            im2=im2.rotate(angle,center=(fx,fy-35),resample=Image.Resampling.NEAREST)
            y+=round(min(30,hit*60))
        xx=round(px-left)
        ImageDraw.Draw(im,"RGBA").ellipse((xx-16,y-3,xx+16,y+1),fill=(14,6,10,95))
        im.paste(im2,(xx-fx,y-fy),im2)
    d=ImageDraw.Draw(im,"RGBA")
    for j in range(26):
        age=(clock*2.8+j*.41)%1
        px=round(x-left-20-age*54-j%4*6)
        py=round(155-age*(4+j%13))
        d.ellipse((px-2,py-1,px+2,py+1),fill=(236,161,97,round((1-age)*99)))
    if 1.25<=t<1.67:
        k=(t-1.25)/.42
        d=ImageDraw.Draw(im,"RGBA")
        for i in range(14):
            ang=i*2.4
            r=8+k*(23+i*3)
            ax,ay=math.cos(ang),math.sin(ang)
            d.line((133+ax*r,110+ay*r,133+ax*(r+7),110+ay*(r+7)),fill=(255,206,133,int(245*(1-k))))
        im=Image.blend(im,Image.new("RGB",im.size,"#ffe6bf"),.42*max(0,1-6*k))
    zoom=1+.29*math.exp(-((t-1.32)/.38)**2)
    w,h=round(320/zoom),round(180/zoom)
    x0=round((320-w)*.42)
    y0=round((180-h)*.62+min((180-h)*.25,5)*math.sin(80*t)*math.exp(-hit*7))
    return im.crop((x0,y0,x0+w,y0+h))


def crossing(im,t):
    sheet=art("vehicles/iso_units/humvee_sheet.png")
    car=sheet.crop((144,0,180,26))
    for i in range(3):
        y=round(367-98*t+i*41)
        x=314+i%2*9
        d=ImageDraw.Draw(im,"RGBA")
        for j in range(12):
            px=x+round(math.sin(j*2.2+t*4)*(.5*j+4))
            py=y+10+j*2
            d.ellipse((px-3,py-2,px+3,py+2),fill=(238,183,107,78-j*6))
        im.paste(car,(x-18,y-13),car)
    return im


def insert_audio(mix,events,fps,rate):
    import wave
    for frame,kind,frames in reversed(events):
        sound=np.zeros(round(frames*rate/fps))
        cues=[(0,"tension_hit",.36),(1.05,"whoosh",.42),(1.25,"hit_heavy",.83),(1.52,"hit_impact",.31)] if kind=="escape" else [(0,"engine_roar",.65),(1.7,"tire_screech",.29),(4.65,"door_thunk",.35)]
        if kind=="drive":
            t=np.arange(len(sound))/rate
            phase=2*np.pi*(49*t+7*t*t)
            sound+=1550*np.sin(phase)+640*np.sin(phase*2.05)
        for at,name,gain in cues:
            with wave.open(str(LIB/"sfx"/(name+".wav")),"rb") as w:
                raw=np.frombuffer(w.readframes(w.getnframes()),"<i2").reshape(-1,w.getnchannels()).mean(1)
                data=np.interp(np.arange(0,len(raw),w.getframerate()/rate),np.arange(len(raw)),raw)
            part=sound[round(at*rate):][:len(data)]
            part+=gain*data[:len(part)]
        for a in (sound,sound[::-1]):
            a[:1200]*=np.linspace(0,1,1200)
        pos=round(frame*rate/fps)
        mix=np.concatenate((mix[:pos],sound,mix[pos:]))
    return mix
