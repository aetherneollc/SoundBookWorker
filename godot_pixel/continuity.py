"""Time inserts against actual speech, not a particular episode's frame numbers."""
import math
import wave
from functools import lru_cache
import numpy as np
from PIL import Image, ImageDraw, ImageOps
from action_direction import LIB, DEPOT, art, cockpit


def direction(stage, events, brief, folder):
    fps=stage["fps"]
    cuts={}
    lines=[c for c in stage["captions"] if c.get("kind")=="dialogue"]
    spans=[(c["start_frame"],c["end_frame"]) for c in lines]
    for track in stage["audio_tracks"]:
        if track.get("role")!="speech":
            continue
        with wave.open(str(folder/track["file"]),"rb") as w:
            a=track["start_ms"]*.001*fps
            spans.append((math.floor(a),math.ceil(a+w.getnframes()*fps/w.getframerate())))
    events[:]=[(at,kind,n) for at,kind,n in events if not any(a<at<b for a,b in spans)]
    shots=stage["shots"]
    for frame,kind,length in events:
        if kind!="drive": continue
        i=next((i for i,s in enumerate(shots) if s["scene_id"]==DEPOT and s["end_frame"]==frame),None)
        if i is None or not i: continue
        boundary=shots[i]["start_frame"]
        cuts["convoy"]=[boundary,frame]
        prev=shots[i-1]
        start=max([prev["start_frame"],boundary-round(fps*3.4)]+[b+2 for a,b in spans if a<boundary])
        if prev["scene_id"]=="apoc_highway_outpost" and boundary-start>=fps*2.1:
            cuts["board"]=[start,boundary]
        if i+1<len(shots) and shots[i+1]["scene_id"]=="apoc_ruined_street":
            cuts["arrive"]=[frame,length-round(fps*1.88),length]
    if "录音" in brief and any(k in brief for k in ("广播","信号","求救")):
        clues=[c for c in lines if any(k in c["text"] for k in ("声音","广播","信号","录音"))]
        if len(clues)>1:
            cuts["signal"]=[c["start_frame"] for c in (clues[0],clues[-1])]
    return cuts


@lru_cache(96)
def suv(row,col):
    sheet=art("props/wasteland_suv_side__apoc_survivor_v3/sheet.png")
    frame=sheet.crop((224*col,96*row,224*(col+1),96*(row+1)))
    return ImageOps.mirror(frame)


def exterior(progress,arrival=False):
    p=min(1,max(0,progress))
    sid="apoc_ruined_street" if arrival else "apoc_highway_outpost"
    if arrival:
        # A hard braking cut, then the authored driver exit.
        d=round(180*max(0,1-p/.32)**2)
        row,col=(7,(-round(d/5.027))%24) if d else (5,min(31,round(31*(p-.32)/.68)))
        x=62-d
    else:
        d=round(239*max(0,(p-.71)/.29)**2)
        row,col=(7,round(d/5.027)%24) if d else (4,min(31,round(31*p/.71)))
        x=63+d
    left=round(142+28*p)
    im=art("scenes/"+sid+"/bg.png").crop((left,140,left+320,320)).convert("RGB")
    draw=ImageDraw.Draw(im,"RGBA")
    draw.ellipse((x+8,141,x+187,155),fill=(16,12,18,138))
    car=suv(row,col)
    im.paste(car,(x,54),car)
    if d:
        for j in range(28):
            age=(p*4+j*.179)%1
            px=x+39-round(age*64)
            py=146-round(age*(9+j%11))
            draw.ellipse((px-4,py-2,px+4,py+2),fill=(234,162,102,round(104*(1-age))))
    return im


def driving_frame(tick,fps,cuts):
    if "arrive" in cuts:
        _,start,end=cuts["arrive"]
        if tick>=start:
            return exterior((tick-start)/max(1,end-start-1),True)
    return cockpit(tick/fps)


def cue_audio(mix,cuts,events,fps,rate):
    def at(frame):
        return round((frame+sum(n for a,k,n in events if a<=frame))*rate/fps)
    def add(pos,sound):
        if pos<0 or pos>=len(mix):return
        part=mix[pos:pos+len(sound)]
        part+=sound[:len(part)]
    def thump(pos):
        t=np.arange(round(.26*rate))/rate
        add(pos,5100*np.exp(-23*t)*np.sin(2*np.pi*(122*t-160*t*t)))
    if "board" in cuts:
        a,b=cuts["board"]
        thump(at(a+round(.68*(b-a))))
    if "convoy" in cuts:
        a,b=cuts["convoy"]
        start=at(a)
        n=round((b-a)*rate/fps)
        t=np.arange(n)/rate
        gain=np.minimum(1,t*4)*np.minimum(1,(t[-1]-t)*5)
        add(start,1200*gain*np.sin(2*np.pi*(47*t+2*t*t)))
    if "arrive" in cuts:
        a,start,end=cuts["arrive"]
        thump(at(a)-round((end-start)*.57*rate/fps))
    # A repeatable two-pulse identification tone gives the reveal an audible clue.
    rng=np.random.default_rng(42)
    t=np.arange(round(.76*rate))/rate
    signal=np.zeros_like(t)
    for offset,hz in ((.06,822),(.29,618)):
        k=t-offset
        signal+=np.sin(2*np.pi*k*hz)*np.clip(np.minimum(k,.146-k)*110,0,1)*1150
    signal+=rng.normal(size=len(t))*320*np.minimum(1,np.minimum(t,t[-1]-t)*20)
    for frame in cuts.get("signal",[]):add(at(frame),signal)
    for a,kind,n in events:
        if kind=="escape":
            base=at(a)-round(n*rate/fps)
            if "board" in cuts:
                t=np.arange(round(rate*.86))/rate
                add(base+round(rate*1.96),2400*np.sin(2*np.pi*(110*t-35*t*t))*np.sin(np.pi*t/.86)**2)
            for j in range(15):
                p=j*.212+(.125 if j>=6 else 0)
                if p+.1>n/fps:break
                u=np.arange(round(rate*.105))/rate
                add(base+round(rate*p),np.exp(-u*42)*(2000*np.sin(2*np.pi*94*u)+rng.normal(size=len(u))*780))
    return mix

def rendezvous(stage,lib,tick,length):
    """Match the first staged pose. The foreground vehicle motivates the cut."""
    from offline_preview import scene, NEAR
    from action_direction import escape
    fps=stage["fps"]
    q=stage["shots"][0]
    seconds=(tick-length)/fps
    actor=next((a for a in q["actors"] if stage["cast"][a["id"]]["char_id"]=="apoc_survivor_v3"),None)
    if q["scene_id"]!="apoc_highway_outpost" or not actor or seconds < -1.56:
        return escape(tick/fps)
    if seconds < -1.08:
        im=escape(tick/fps).resize((320,180),NEAR)
    else:
        shot=dict(q,actors=[])
        for a in q["actors"]:
            if a is not actor:
                shot["actors"].append(a)
                continue
            tr=dict(a["tracks"][0])
            if seconds<-.14:
                v=min(1,(-seconds-.14)/.94)
                x,y=tr["from"]
                tr["from"]=tr["to"]=[round(x-86*v*v),y]
                tr["action"]="run" if v>.42 else "walk"
                tr["start_frame"]=-round((1-v)*fps)
            shot["actors"].append(dict(a,tracks=[tr]))
        im=scene(stage,lib,shot,0).resize((320,180),NEAR)
    # The vehicle crosses the lens right to left, hiding the cut behind its doors.
    if -1.56<=seconds<-.60:
        img=ImageOps.mirror(suv(7,tick%24)).resize((896,384),NEAR)
        im.paste(img,(round(-288-1450*(seconds+1.08)),-120),img)
    return im


def write_timeline(folder,prefix,stage,events):
    fps=stage["fps"]
    def tc(f):
        secs,ms=divmod(round(f*1000/fps),1000)
        mins,s=divmod(secs,60)
        return f"{mins//60:02}:{mins%60:02}:{s:02},{ms:03}"
    rows=[]
    for c in stage["captions"]:
        if c.get("kind")!="dialogue":continue
        a,b=c["start_frame"],c["end_frame"]
        if any(a<at<b for at,_,_ in events):
            raise ValueError("Insert splits dialogue")
        shift=sum(n for at,_,n in events if at<=a)
        rows.append(f'{len(rows)+1}\n{tc(a+shift)} --> {tc(b+shift)}\n{c["speaker"]}  {c["text"]}\n')
    (folder/(prefix+".zh.srt")).write_text("\n".join(rows),encoding="utf-8-sig")
