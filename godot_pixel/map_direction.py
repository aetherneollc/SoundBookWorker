"""Use a fitted landscape camera and unit-size sprites on strategic maps."""
import json
import shutil
from pathlib import Path


def apply_map_scale(stage, library):
    cache = {}
    changed = 0
    progress = {}
    for shot in stage["shots"]:
        sid = shot.get("scene_id")
        if not sid or shot.get("is_credits") or shot.get("camera_locked") or shot.get("map_scale_applied"):
            continue
        if sid not in cache:
            path = Path(library)/"scenes"/sid/"scene.json"
            cache[sid] = json.loads(path.read_text(encoding="utf8")) if path.is_file() else {}
        data = cache[sid]
        if "iso_battlefield" not in data:
            continue
        actors = shot.get("actors", [])
        if not actors:
            continue
        if sid == "iso_wasteland_stronghold":
            _pack_convoy(Path(library))
        shot["camera"]["landscape"] = dict(x=0,y=0,zoom=1,fit=True)
        shot["view_kind"] = "fit"
        shot["shot_type"] = "establish_wide"
        shot["map_scale_applied"] = True
        shot["coverage"] = dict(purpose="context", subjects=[a["id"] for a in actors])
        start, end = shot["start_frame"], shot["end_frame"]
        advance = sid == "iso_wasteland_stronghold" and len(actors)==2 and not shot.get("events") and all(
            len(a["tracks"])==1 and a["tracks"][0]["action"]=="idle" and
            a["tracks"][0]["from"]==a["tracks"][0]["to"] and a["tracks"][0]["from"][1]==290 and 185 <= a["tracks"][0]["from"][0] <= 275
            for a in actors)
        frame_count = end-start
        fps = stage.get("fps",24)
        current_y, index = progress.get(sid, (290,0))
        move = advance and index % 3 != 2 and frame_count >= 2*fps and current_y > 101
        walks = {}
        if move:
            for actor in actors:
                cid = stage.get("cast",{}).get(actor["id"],{}).get("char_id")
                path = Path(library)/"characters"/str(cid)/"character.json"
                if path not in cache:
                    cache[path] = json.loads(path.read_text(encoding="utf8")) if path.is_file() else {}
                spec = cache[path].get("actions",{}).get("walk",{})
                if "back" not in spec.get("directions",{}):
                    move = False
                    break
                walks[actor["id"]] = spec
        next_y = max(98,current_y-27) if move else current_y
        progress[sid] = (next_y,index+1)
        for n, actor in enumerate(actors):
            for track in actor["tracks"]:
                track["scale"] = 2
                # Keep the party on the west shoulder, clear of the convoy.
                if sid == "iso_wasteland_stronghold":
                    for key in ("from","to"):
                        x,y = track[key]
                        if y == 290 and 185 <= x <= 275:
                            track[key] = [round(205+(x-196)*.74),current_y]
            if move:
                base = actor["tracks"][0]
                begin = start+round(fps*(.25+n*.19))
                stop = min(end-2,begin+round(fps*1.55))
                dest = [base["from"][0],next_y]
                spec = walks[actor["id"]]
                rate = (current_y-next_y)*fps/((stop-begin)*spec.get("stride_px",4)*spec.get("fps",8))
                actor["tracks"] = [{**base,"end_frame":begin},
                    {**base,"action":"walk","rate":rate,"dir":"back","start_frame":begin,"end_frame":stop,"to":dest},
                    {**base,"start_frame":stop,"from":dest,"to":dest}]
            for key,t,point in (("input_world_snapshot",0,"from"),("exit_world_snapshot",-1,"to")):
                state = shot.get(key,{}).get("actors",{}).get(actor["id"])
                if state and actor["tracks"]:
                    state["x"],state["y"] = actor["tracks"][t][point]
        changed += 1
    activate_settlement(stage, Path(library))
    return changed


def _pack_convoy(library):
    source = Path(__file__).resolve().parent/"library"/"vehicles"/"iso_units"
    target = library/"vehicles"/"iso_units"
    for name in ("humvee_sheet.png","tank_sheet.png"):
        if (source/name).exists() and not (target/name).exists():
            target.mkdir(parents=True,exist_ok=True)
            shutil.copyfile(source/name,target/name)


def activate_settlement(stage, library):
    # This map is authored for the relief column. Other worlds keep their own routes.
    sid = "iso_wasteland_stronghold"
    selected = [q for q in stage["shots"] if q.get("scene_id")==sid and q.get("map_scale_applied")
                and not q.get("camera_locked") and not q.get("is_credits")]
    if not selected:
        return
    art = Path(__file__).resolve().parent/"library"/"scenes"/sid/"oasis.png"
    target = library/"scenes"/sid/"oasis.png"
    walker = library/"characters"/"apoc_survivor_v3"/"sheet.png"
    car = library/"vehicles"/"iso_units"/"humvee_sheet.png"
    if not (art.is_file() and walker.is_file() and car.is_file()):
        return
    if target.resolve()!=art.resolve():
        shutil.copyfile(art,target)
    start=selected[0]["start_frame"]
    for q in selected:
        if "settlement_start" in q:
            continue
        q["settlement_start"]=start
        for actor in q["actors"]:
            for tr in actor["tracks"]:
                for k in ("from","to"):
                    x,y=tr[k]
                    if x in (205,260):
                        tr[k]=[275 if x==205 else 356,y]
            for k,ti,which in (("input_world_snapshot",0,"from"),("exit_world_snapshot",-1,"to")):
                state=q.get(k,{}).get("actors",{}).get(actor["id"])
                if state and actor["tracks"]:
                    state["x"],state["y"]=actor["tracks"][ti][which]
        # Cut between master and district views. Keep a steady scale inside each pan.
        secs=(q["start_frame"]-start)/stage.get("fps",24)
        cam=q["camera"]["landscape"]
        if 10<=secs<22:
            cam.update(fit_zoom=1.5,fit_pan=[360,155])
        elif 27<=secs<38:
            cam.update(fit_zoom=1.5,fit_pan=[243,170])
        elif 43<=secs<55:
            cam.update(fit_zoom=1.5,fit_pan=[352,204])


def settlement_audio(stage,folder):
    """Quiet stereo ambience timed to the convoy's arrival, transfer and departure."""
    import wave
    import numpy as np
    shots=[q for q in stage["shots"] if "settlement_start" in q]
    if not shots:
        return
    fps=stage["fps"]
    start=shots[0]["settlement_start"]
    n=round((shots[-1]["end_frame"]-start)*48000/fps)
    t=np.arange(n,dtype=np.float32)/48000
    rng=np.random.default_rng(802)
    tick=(t*fps+76)%624
    progress=np.where(tick<172,tick,np.maximum(172,tick-180))
    distance=np.abs(386-progress*1.18-180)
    envelope=np.clip(1-distance/245,0,1)
    idle=np.clip(np.minimum(tick-166,357-tick)/10,0,1)
    rev=90-41*idle+2*np.sin(t*12)
    phase=np.cumsum(rev,dtype=np.float64)*(2*np.pi/48000)
    motor=envelope*(.029*np.sin(phase)+.013*np.sin(phase*2)+.008*np.sin(phase*3.01))
    stereo=np.stack([motor*.66,motor],axis=1)
    def add(at,pan,dur,hz,level,decay,sweep=0,hiss=0):
        a=round(at*48000)
        if a<0 or a>=n:
            return
        tt=t[:min(n-a,round(dur*48000))]
        tone=np.sin(2*np.pi*(hz*tt+.5*sweep*tt**2))
        signal=level*(tone+hiss*rng.normal(size=len(tt)))*np.exp(-tt*decay)*np.clip(np.minimum(tt,tt[-1]-tt)*250,0,1)
        stereo[a:a+len(tt)]+=signal[:,None]*np.array([1-pan,1+pan])
    for origin in range(-76,n*fps//48000,624):
        for k in (172,352):
            add((origin+k)/fps,.24,.48,96,.032,9,60,.42)
        for k in (244,254,335,345):
            add((origin+k)/fps,.28,.22,161,.07,22,-70,.16)
            add((origin+k+1)/fps,.28,.13,374,.032,27,0,.2)
        for k in (22,25,31):
            add((origin+k)/fps,-.52,.115,2140,.012,12,5800)
    gain=np.zeros(n,dtype=np.float32)
    for q in shots:
        a=round((q["start_frame"]-start)*48000/fps)
        b=round((q["end_frame"]-start)*48000/fps)
        insert=q.get("insert",{})
        if insert:
            a+=round(insert.get("last",q["end_frame"]-q["start_frame"])*48000/fps)
        if b>a:
            gain[a:b]=np.clip(np.minimum(t[:b-a],t[:b-a][::-1])*6,0,1)
    path=Path(folder)/"settlement.wav"
    with wave.open(str(path),"wb") as wf:
        wf.setparams((2,2,48000,0,"NONE",""))
        wf.writeframes((np.clip(stereo*gain[:,None],-1,1)*32767).astype("<i2").tobytes())
    stage["audio_tracks"].append(dict(file=path.name,start_ms=round(start*1000/fps),volume=1.))
