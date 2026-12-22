"""Local CPU preview of staged dialogue, walking and settlement transitions."""
from functools import lru_cache
from pathlib import Path
import json, math, subprocess, sys, wave
import numpy as np
from PIL import Image, ImageDraw, ImageFont, ImageOps
import imageio_ffmpeg

ROOT=Path(__file__).resolve().parent
NEAR=Image.Resampling.NEAREST
TOWN="iso_wasteland_stronghold"
CITY="iso_ming_walled_city"
COATS=["#277774","#a63826","#e8c485","#39527c","#854d32"]


def read(path):
    return json.loads(path.read_text("utf-8-sig"))


@lru_cache(None)
def atlas(path):
    return read(path/"character.json"),Image.open(path/"sheet.png").convert("RGBA")


@lru_cache(768)
def sprite(path,action,direction,index,flip,style=-1):
    doc,sheet=atlas(path)
    a=doc["actions"][action]
    row=a["directions"].get(direction) or next(iter(a["directions"].values()))
    w,h=doc["cell"]
    x,y=index*w,row["row"]*h
    im=sheet.crop((x,y,x+w,y+h))
    fx,fy=doc["foot"]
    if style>=0:
        scale=19/h
        im=im.resize((round(w*scale),19),Image.Resampling.LANCZOS)
        fx,fy=round(fx*scale),round(fy*scale)
        mask=im.getchannel("A").point(lambda z:255 if z>95 else 0)
        coat=ImageOps.colorize(im.convert("L"),"#151626",COATS[style],whitepoint=145)
        im.paste(coat.crop((0,6,im.width,13)),(0,6))
        im.putalpha(mask)
    if flip:
        im=ImageOps.mirror(im)
        fx=im.width-fx
    return im,fx,fy


def person(canvas,path,x,y,action,seconds,flip,direction="side",style=-1):
    actions=atlas(path)[0]["actions"]
    if action not in actions:
        action="idle"
    a=actions[action]
    frame=int(seconds*a.get("fps",8))%a["frames"]
    im,fx,fy=sprite(path,action,direction,frame,flip,style)
    r=5 if style>=0 else 15
    x,y=round(x),round(y)
    ImageDraw.Draw(canvas,"RGBA").ellipse((x-r,y-r//4,x+r,y+1),fill=(32,18,24,94))
    canvas.paste(im,(x-fx,y-fy),im)


def routes(sid,t):
    if sid==TOWN:
        for i in range(16):
            sign=1 if i%2 else -1
            x=((i//2)*85+sign*t*19+34*(i%2))%680-20
            yield x,154 if sign==1 else 168,sign<0,i,"side"
        for i in range(12):
            sign=1 if i%2 else -1
            y=((i//2)*67+sign*t*15+22*(i%2))%402-20
            x=284 if sign==1 else 347
            if 134<y<185:
                x+=9*math.sin(math.pi*(y-134)/51)
            yield x,y,False,i+16,"front" if sign==1 else "back"
    elif sid==CITY:
        for i,(a,b) in enumerate([((305,262),(399,203)),((406,226),(338,273)),((245,114),(301,152)),((292,162),(255,129))]):
            for j in range(3):
                u=.5-.49*math.cos(t*.35+j*.54+i*1.75)
                x,y=[p+(q-p)*u for p,q in zip(a,b)]
                yield x,y,(b[0]-a[0])*math.sin(t*.35+j*.54+i*1.75)<0,i*3+j,"side"


@lru_cache(12)
def background(path):
    return Image.open(path).convert("RGB")


def vista(sid,t,convoy_time=None):
    root=ROOT/"library"
    im=background(root/"scenes"/sid/("oasis.png" if sid==TOWN else "bg.png")).copy()
    path=root/"characters"/("apoc_survivor_v3" if sid==TOWN else "ming_courier_r2")
    for x,y,flip,i,direction in sorted(routes(sid,t),key=lambda p:p[1]):
        waiting=False
        if convoy_time is not None and direction=="side":
            sign=-1 if flip else 1
            start=(i//2)*85+34*(i%2)-20
            if sign>0 and start<320 or sign<0 and start>=320:
                limit=287 if sign>0 else 348
                x=start+sign*convoy_time*19
                waiting=sign*(x-limit)>=0
                if waiting:x=limit
            else:
                x=start+sign*convoy_time*19
        person(im,path,x,y,"idle" if waiting else "walk",t*.72+i*.13,flip,direction,i%5)
    if sid==TOWN:
        im=im.point([round((x/255)**1.16*top) for top in (217,168,150) for x in range(256)])
        im=Image.blend(im,Image.new("RGB",im.size,"#281e36"),.16)
    if sid==CITY:
        im=Image.blend(im,Image.new("RGB",im.size,"#122449"),.35)
    return im


def interp(a,b,u):
    return [round(x+(y-x)*u) for x,y in zip(a,b)]


def scene(stage,lib,q,f):
    sid=q["scene_id"]
    u=(f-q["start_frame"])/max(1,q["end_frame"]-q["start_frame"]-1)
    u=u*u*(3-2*u)
    fps=stage["fps"]
    if sid in (CITY,TOWN) and not q["actors"]:
        convoy=stage.get("cuts",{}).get("convoy")
        dt=(f-q["start_frame"])/fps if convoy and convoy[0]==q["start_frame"] else None
        im=vista(sid,f/fps,dt)
        if dt is not None:
            from action_direction import crossing
            im=crossing(im,dt)
        k=round(16*u)
        return im.crop((k,k//2,640-k,360-k//2))
    folder=lib/"scenes"/sid
    im=background(folder/"bg.png").copy()
    if sid=="ming_river_dock" and stage.get("lantern_cue") is not None:
        d=ImageDraw.Draw(im,"RGBA")
        for i,x in enumerate((196,226,259)):
            age=f-stage["lantern_cue"]-i*9
            if age<0:continue
            y=196-i*2
            for r in range(10,1,-1):
                d.ellipse((x-r,y-r,x+r,y+r),fill=(255,146,46,round(27+6*math.sin(age*.3))))
            d.rectangle((x-1,y-2,x+1,y+1),fill="#ffec98")
            for j in range(5):
                a=x+round(2*math.sin(age*.24+j))
                d.line((a-1,207+j*2,a+2,207+j*2),fill=(255,204,90,145-j*22))
    actors=[]
    for a in q["actors"]:
        tr=next((v for v in a["tracks"] if v["start_frame"]<=f<v["end_frame"]),None)
        if not tr:continue
        dt=f-tr["start_frame"]
        x,y=interp(tr["from"],tr["to"],dt/max(1,tr["end_frame"]-tr["start_frame"]))
        path=lib/"characters"/stage["cast"][a["id"]]["char_id"]
        actors.append((y,x,path,tr,dt))
    for y,x,path,tr,dt in sorted(actors,key=lambda a:a[0]):
        person(im,path,x,y,tr["action"],dt/fps,tr.get("facing",1)<0,tr.get("dir","side"))
    cam=q["camera"]["landscape"]
    pos=[cam["x"],cam["y"]]
    x,y=interp(cam.get("pan_from",pos),cam.get("pan_to",pos),u)
    z=cam.get("zoom",1)
    w,h=round(320/z),round(180/z)
    if not cam.get("pan_from") and z==1 and actors:
        y-=round(7*(1-u))
    x=max(0,min(im.width-w,x))
    y=max(0,min(im.height-h,y))
    return im.crop((x,y,x+w,y+h))


def mix_audio(folder,stage,events=()):
    rate=48000
    mix=np.zeros(round(stage["total_frames"]*rate/stage["fps"]))
    for a in stage["audio_tracks"]:
        with wave.open(str(folder/a["file"]),"rb") as w:
            if w.getsampwidth()!=2:
                raise ValueError("Expected 16-bit PCM audio")
            data=np.frombuffer(w.readframes(w.getnframes()),dtype="<i2").reshape(-1,w.getnchannels()).mean(1)
            x=np.interp(np.arange(0,len(data),w.getframerate()/rate),np.arange(len(data)),data)
        start=round(a["start_ms"]*rate/1000)
        if a.get("role")=="speech" and np.std(x)<30:
            raise ValueError("Silent voice track")
        if a.get("loop"):
            x=np.resize(x,len(mix)-start)
        part=mix[start:start+len(x)]
        part+=x[:len(part)]*a["volume"]*(1 if a.get("role")=="speech" else .55)
    if events:
        from action_direction import insert_audio
        mix=insert_audio(mix,events,stage["fps"],rate)
    if stage.get("cuts") or events:
        from continuity import cue_audio
        cue_audio(mix,stage.get("cuts",{}),events,stage["fps"],rate)
    if np.max(abs(mix))<1:
        raise ValueError("Empty soundtrack")
    path=folder/("action_mix.wav" if events else "offline_mix.wav")
    with wave.open(str(path),"wb") as w:
        w.setparams((1,2,rate,0,"NONE","none"))
        w.writeframes((mix*(29000/np.max(abs(mix)))).astype("<i2").tobytes())
    return path


def inspect_movie(target,expected,fps):
    """Decode both streams. Reject blank frames, long holds and broken audio."""
    ff=imageio_ffmpeg.get_ffmpeg_exe()
    raw=subprocess.check_output([ff,"-v","error","-xerror","-i",str(target),"-map","0:v:0",
        "-vf","scale=96:54","-pix_fmt","gray","-f","rawvideo","pipe:1"])
    frames=np.frombuffer(raw,np.uint8).reshape(-1,54,96)
    if len(frames)!=expected:
        raise RuntimeError("Decoded frame mismatch")
    black=int((frames.max(axis=(1,2))<8).sum())
    if black:raise RuntimeError(f"Black frames: {black}")
    audio=subprocess.check_output([ff,"-v","error","-xerror","-i",str(target),"-map","0:a:0",
        "-ar","16000","-ac","1","-f","s16le","pipe:1"])
    y=np.frombuffer(audio,"<i2").astype(float)/32768
    if not len(y) or abs(len(y)/16000-expected/fps)>.1 or np.std(y)<.0005:
        raise RuntimeError("Missing, silent or misaligned audio")
    last=longest=0
    for a,b in zip(frames,frames[1:]):
        last=last+1 if np.abs(a[:46].astype(int)-b[:46]).mean()<.08 else 0
        longest=max(last,longest)
    return dict(black_frames=black,audio_seconds=round(len(y)/16000,3),
                audio_peak=round(float(np.max(abs(y))),4),longest_hold=round(longest/fps,3))


def render(folder,action_brief=None):
    stage=read(folder/"stage.json")
    lib=folder/stage["library"]
    font=ImageFont.truetype("msyhbd.ttc",32)
    small=ImageFont.truetype("msyh.ttc",23)
    title=read(folder/"plan.json")["title"] if (folder/"plan.json").exists() else folder.name
    dock=next((q["start_frame"] for q in stage["shots"] if q["scene_id"]=="ming_river_dock"),None)
    if dock is not None and any("三盏灯" in c["text"] for c in stage["captions"]):
        stage["lantern_cue"]=dock
    rain=any(e.get("kind")=="rain" for q in stage["shots"] for e in q["events"])
    from action_direction import schedule,escape
    from continuity import direction,driving_frame,exterior,rendezvous,write_timeline
    source=action_brief or folder/"brief.txt"
    brief=source.read_text("utf-8-sig") if source.exists() else ""
    events=schedule(stage,brief)
    cuts=stage["cuts"]=direction(stage,events,brief,folder)
    prefix="action" if events else "offline"
    expected=stage["total_frames"]+sum(e[2] for e in events)
    wav=mix_audio(folder,stage,events)
    cmd=[imageio_ffmpeg.get_ffmpeg_exe(),"-v","error","-y","-f","rawvideo","-pix_fmt","rgb24","-s","1280x720","-r",str(stage["fps"]),"-i","pipe:0","-i",str(wav),"-c:v","libx264","-preset","veryfast","-crf","16","-pix_fmt","yuv420p","-c:a","aac","-movflags","+faststart",str(folder/(prefix+".partial.mp4"))]
    with subprocess.Popen(cmd,stdin=subprocess.PIPE) as enc:
        for f in range(stage["total_frames"]):
            for start,kind,length in events:
                if start==f:
                    for tick in range(length):
                        if kind=="escape":
                            extra=rendezvous(stage,lib,tick,length) if "board" in cuts else escape(tick/stage["fps"])
                        else:
                            extra=driving_frame(tick,stage["fps"],cuts)
                        enc.stdin.write(extra.resize((1280,720),NEAR).tobytes())
            q=next(q for q in stage["shots"] if q["start_frame"]<=f<q["end_frame"])
            a,b=cuts.get("board",(-1,-1))
            if q.get("is_credits") and "convoy" in cuts:
                im=vista(TOWN,f/stage["fps"])
                pad=round(42*(1-(f-q["start_frame"])/(q["end_frame"]-q["start_frame"])))
                im=im.crop((pad,pad//2,640-pad,360-pad//2))
            else:
                im=exterior((f-a)/(b-a-1)) if a<=f<b else scene(stage,lib,q,f)
            im=im.resize((1280,720),NEAR)
            draw=ImageDraw.Draw(im,"RGBA")
            if q.get("is_credits") or f>=stage["chapter_end_frame"] and not q["actors"] and q["scene_id"] not in (CITY,TOWN):
                draw.rectangle((0,0,1280,720),fill=(10,13,22,194))
                draw.text((640,283),title,font=font,anchor="mm",fill="#ffd998")
                for i,line in enumerate((folder/"credits.txt").read_text("utf8").splitlines()):
                    draw.text((640,375+34*i),line,font=small,anchor="mm",fill="white")
            if rain and not q.get("is_credits"):
                for i in range(220):
                    x=(i*331-f*(5+i%3))%1290
                    y=(i*157+f*(19+i%7))%750-20
                    draw.line((x,y,x-4,y+14),fill=(212,226,246,48+i%40),width=1+i%2)
            for c in stage["captions"]:
                if c["start_frame"]<=f<c["end_frame"] and c.get("kind")=="dialogue":
                    text=c["speaker"]+"  "+c["text"]
                    width=draw.textlength(text,font=font)
                    draw.rounded_rectangle((620-width/2,633,660+width/2,692),8,fill=(8,12,21,185))
                    draw.text((640,661),text,anchor="mm",font=font,fill="#fff4d6")
            enc.stdin.write(im.tobytes())
        enc.stdin.close()
        if enc.wait():raise RuntimeError("encoding failed")
    target=folder/(prefix+".partial.mp4")
    frames,_=imageio_ffmpeg.count_frames_and_secs(str(target))
    if frames!=expected:
        raise RuntimeError("Frame mismatch")
    metrics=inspect_movie(target,expected,stage["fps"])
    write_timeline(folder,prefix,stage,events)
    target.replace(folder/(prefix+".mp4"))
    (folder/(prefix+"_qc.json")).write_text(json.dumps(dict(metrics=metrics,frames=frames,events=events,cuts=cuts,fps=stage["fps"],voice=stage.get("voice_engine"),speech=sum(a.get("role")=="speech" for a in stage["audio_tracks"]))),"utf8")


    return prefix+".mp4"


if __name__=="__main__":
    render(Path(sys.argv[1]),Path(sys.argv[2]) if len(sys.argv)>2 else None)
