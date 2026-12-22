"""Voice-timed edits for manifest films. Never shorten an authored action or event."""
import math
from copy import deepcopy

def install_opening(stage):
    if stage.get("opening") != "bridge_escape":
        return False
    drive = next((q for q in stage["shots"] if q.get("drive_fpv",{}).get("vehicle_id")=="wasteland_suv"),None)
    if not drive:
        raise ValueError("Opening requires the SUV cockpit and highway scene")
    spec = dict(drive["drive_fpv"],traffic=False,lane_change=False,deck_break_m=94.0,
        speed_profile=[dict(frame=f,speed=v) for f,v in [(0,9),(52,9),(89,5),(124,0)]],
        lateral_keys=[[0,2.1],[42,2.1],[73,7.9],[85,8.22],[118,7.5]],
        steering_keys=[[0,0],[28,0],[47,10],[65,4],[76,-10],[94,-4],[120,0]],
        head_yaw_keyframes=[[0,0],[32,0],[53,-6],[76,-10],[108,0]],
        head_pitch_keyframes=[[0,0],[40,0],[65,-3],[89,1],[125,0],[147,-5],[193,0]])
    for shot in stage["shots"][:3]:
        for key in ("scene_id","scene_state","camera","actors","props","input_world_snapshot","exit_world_snapshot"):
            shot[key] = deepcopy(drive[key])
        for key in ("coverage","performance_cue","shot_type"):
            shot.pop(key,None)
        shot.update(drive_fpv=deepcopy(spec),narrative_role="vehicle_transition",flashforward=True)
    return True


def cut_to_voice(stage, lines):
    shots = stage["shots"]
    caps = stage["captions"]
    if len(shots)!=len(caps) or len(lines)!=len(shots):
        raise ValueError("Voice cut needs one caption and one recording per shot")
    fps = stage["fps"]
    cursor = 0
    for i,(q,c,line) in enumerate(zip(shots,caps,lines)):
        start,end = q["start_frame"],q["end_frame"]
        if c["start_frame"] != start or (line.get("text") and line["text"]!=c["text"]):
            raise ValueError(f"Caption mismatch at {q['id']}")
        delta = cursor-start
        length = end-start
        voice = math.ceil(line["seconds"]*fps)
        if voice>length:
            raise ValueError(f"Recording exceeds slot at {q['id']}")
        tracks = [a["tracks"] for a in q["actors"] if a.get("tracks")]
        if not q.get("events") and not q.get("camera_locked") :
            floor = max([t[-1]["start_frame"]-start+4 for t in tracks]+[0])
            if q.get("flashforward"):
                floor = [57,68,76][i]
            if all(t[-1]["action"]=="idle" for t in tracks):
                length = min(length,max(floor,voice+round(.32*fps),round(2.05*fps)))
        stop = cursor+length
        for ts in tracks:
            for t in ts:
                t["start_frame"]+=delta
                t["end_frame"]+=delta
            ts[-1]["end_frame"]=stop
        for e in q.get("events",[]):
            e["frame"]+=delta
        for key,f in (("input_world_snapshot",cursor),("exit_world_snapshot",stop)):
            if key in q:
                q[key]["frame"]=f
        for obj in (q,c,line):
            obj.update(start_frame=cursor,end_frame=stop)
        cursor=stop
    stage.update(total_frames=cursor,chapter_end_frame=cursor)
    return cursor


def add_road_audio(stage, folder):
    """Procedural road noise, braking and radio squelch, synced to the picture edit."""
    import wave
    import numpy as np
    rate = 48000
    fps = stage["fps"]
    rng = np.random.default_rng(42)
    drives = []
    for shot in stage["shots"]:
        if shot.get("drive_fpv"):
            if drives and drives[-1][1]==shot["start_frame"]:
                drives[-1][1]=shot["end_frame"]
            else:
                drives.append([shot["start_frame"],shot["end_frame"],shot.get("flashforward")])
    for start,stop,hook in drives:
        t = np.arange(round((stop-start)*rate/fps))/rate
        def envelope(a,b,r=.04):
            return np.clip(np.minimum(t-a,b-t)/r,0,1)
        def tone(hz):
            return np.sin(np.cumsum(np.broadcast_to(hz,t.shape))*2*np.pi/rate)
        speed = np.clip((5.2-t)/3,0,1) if hook else .83+.13*np.sin(t)
        noise = rng.normal(size=t.size)
        rumble = np.convolve(noise,np.ones(48)/7,mode="same")
        sound = (.042*tone(46+speed*51)+.018*tone(92+speed*102)+.034*rumble)*(.25+.75*speed)
        if hook:
            sound += envelope(1.47,4.61,.48)*(.036*tone(890+88*np.sin(t*6)+150*speed)+.025*noise)
            sound += envelope(2.95,3.41)*(.09*rumble+.064*noise)
            sound += envelope(6.1,7.85)*noise*.013
            for a in (6.4,6.77,7.14):
                sound += envelope(a,a+.145,.012)*tone(1060)*.089
        sound *= envelope(-.01,t[-1],.14)
        file = folder/f"road_{start}.wav"
        with wave.open(str(file),"wb") as w:
            w.setparams((1,2,rate,0,"NONE",""))
            w.writeframes((np.clip(sound,-1,1)*32767).astype("<i2").tobytes())
        stage["audio_tracks"].append(dict(file=file.name,start_ms=round(start*1000/fps),volume=.86))
