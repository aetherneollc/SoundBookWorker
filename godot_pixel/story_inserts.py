"""Diegetic inserts. Timings are resolved after dialogue edits, in the final frame clock."""
from pathlib import Path
import math
import re
import wave


def direct_inserts(stage, manifest):
    if manifest.get("insert_style") != "wasteland":
        return
    previous = 0.
    fps = stage["fps"]
    road = next((q["drive_fpv"] for q in stage["shots"] if q.get("drive_fpv") and not q.get("flashforward")), None)
    road_start = None
    for i,(q,c) in enumerate(zip(stage["shots"],stage["captions"])):
        text = c["text"]
        length = q["end_frame"]-q["start_frame"]
        if q.get("camera_locked") or any(e.get("op")!="card" for e in q.get("events",[])):
            continue
        spec = None
        if q.get("flashforward") and "短响" in text:
            # Existing brake sequence carries the sound. Use the same absolute clock.
            spec = dict(kind="radio",pulses=[round(t*fps)-q["start_frame"] for t in (6.4,6.77,7.14)],embedded=True)
        elif "电台忽然响" in text or "三声短响" in text or "自己的声音" in text:
            spec = dict(kind="radio",pulses=[11] if "忽然" in text else [] if "自己的声音" in text else [11,20,29])
            if "忽然" in text:
                spec["last"] = min(length,49)
        elif re.search("新划痕|折痕恰好|地图上的河道|绕行路线|地图上找到|地图上那里|后门路线|旧地图放|补上检查站|地图上的最后|新增了一个",text):
            progress = min(1.,previous+.10)
            spec = dict(kind="route",previous=previous,progress=progress,last=min(length,63))
            previous=progress
        elif re.search("绿色十字|轻轻的敲击|敲回三下|门缝里|抽开门闩|打开了诊所|最后一盏灯|诊所的灯光|门后轻声",text):
            mode = ("crack" if "门缝里" in text else "unlock" if "门闩" in text else
                    "open" if "打开了" in text else "lit" if re.search("最后一盏灯|诊所的灯光|门后轻声",text) else "closed")
            spec = dict(kind="clinic",beat=mode,pulses=[14] if "敲击" in text else [9,18,27] if "三下" in text else [])
            if "绿色十字" in text:
                spec["first"]=max(0,length-round(1.6*fps))
            if spec["pulses"]:
                spec["last"]=min(length,45)
        elif road and (re.search("越野车驶出|回到车上|侧风把|车灯照亮|便道驶向|楼群出现|烟柱后面|风沙散开",text) or (q.get("chapter_end") and "刹车" in text)):
            if road_start is None or "回到车上" in text or "便道驶向" in text:
                road_start=q["start_frame"]
            spec=dict(kind="road",drive=dict(road,speed=7.5,traffic=False),offset=q["start_frame"]-road_start)
            if q.get("chapter_end"):
                spec.update(drive=stage["shots"][0]["drive_fpv"],offset=0,last=73)
        elif road and "桥面断成" in text:
            spec=dict(kind="road",drive=stage["shots"][0]["drive_fpv"],offset=9,last=92)
        if spec:
            q["insert"]=spec


def cue_inserts(stage, folder):
    import numpy as np
    rate=48000
    fps=stage["fps"]
    rng=np.random.default_rng(135)
    folder=Path(folder)
    for shot in stage["shots"]:
        spec=shot.get("insert")
        if not spec or spec.get("embedded"):
            continue
        length=spec.get("last",shot["end_frame"]-shot["start_frame"])
        samples=np.zeros(round(rate*length/fps))
        def sound(frame, duration, hz, amp, decay, hiss=0.,sweep=0.):
            pos=int(round(frame*rate/fps))
            n=min(round(rate*duration),len(samples)-pos)
            if n<=0 or pos<0:
                return
            t=np.arange(n)/rate
            env=np.minimum(t*400,1)*np.minimum((t[-1]-t)*80,1)*np.exp(-t*decay)
            phase=2*math.pi*(hz*t+sweep*t*t*.5)
            samples[pos:pos+n]+=amp*env*(np.sin(phase)+.28*np.sin(phase*2.07)+hiss*rng.normal(size=n))
        kind=spec["kind"]
        if kind=="radio":
            sound(1,.21,55,.024,12,2)
            for f in spec["pulses"]:
                sound(f,.16,1060,.08,2,.04)
        elif kind=="clinic":
            for f in spec["pulses"]:
                sound(f,.32,127,.19,17,.18,-63)
                sound(f,.12,371,.053,33,.23)
            if spec["beat"]=="unlock":
                sound(.24*length,.38,790,.045,6,.64,-650)
                sound(.65*length,.21,261,.16,26,.36)
            elif spec["beat"]=="open":
                sound(.12*length,.66*length/fps,105,.054,.6,.6,60)
                sound(.86*length,.3,74,.15,16,.18)
        elif kind=="route":
            sound(2,.33,96,.014,8,2)
        elif kind=="road":
            sound(0,length/fps,67,.042,.12,.46,5)
        if not samples.any():
            continue
        path=folder/("foley_%06d.wav"%shot["start_frame"])
        with wave.open(str(path),"wb") as file:
            file.setparams((1,2,rate,0,"NONE",""))
            file.writeframes((np.clip(samples,-1,1)*32767).astype("<i2").tobytes())
        stage["audio_tracks"].append(dict(file=path.name,start_ms=round(shot["start_frame"]*1000/fps),volume=.82))


def story_cues(manifest):
    """Hold a musical cue through reactions, until the next narrative event."""
    active=None
    for shot in manifest["shots"]:
        if manifest.get("insert_style")=="wasteland":
            text=shot.get("caption","")
            if re.search("新划痕|半枚湿泥|断续的三声|没有人回应|三声短响再次|绿色十字|竟然传来",text):
                active="tension"
            elif re.search("驶出围墙|车轮沿着|回到车上|驶向城郊",text):
                active="chase"
            elif re.search("下车查看|找到旧中继站|街道被碎石|后门安全|核对路线|约定在",text):
                active="calm"
            elif "打开了诊所" in text:
                active="aftermath"
        yield active


def radio_reply(stage,folder,ffmpeg):
    """Give the last callback the timbre of the receiver, leaving MOSS masters intact."""
    import subprocess
    if not stage["shots"] or not stage["captions"]:
        return
    last=stage["shots"][-1]
    if not last.get("chapter_end") or last.get("insert",{}).get("kind")!="road":
        return
    folder=Path(folder)
    start_ms=round(1000*last["start_frame"]/stage["fps"])
    for track in stage["audio_tracks"]:
        if track.get("start_ms")!=start_ms or not track["file"].startswith("voice/"):
            continue
        target=folder/"reply.wav"
        subprocess.run([ffmpeg,"-v","error","-y","-i",str(folder/track["file"]),
                        "-af","highpass=f=380,lowpass=f=3200,acompressor=threshold=0.1:ratio=3:makeup=1.6",
                        "-ar","48000",str(target)],check=True)
        track["file"]=target.name
        break
