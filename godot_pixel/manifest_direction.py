"""Direct long, pre-blocked manifest shots without changing the story clock."""
from pathlib import Path
import json
import re

from performance_gate import repair_stage


def direct_manifest(stage, library_root):
    library = Path(library_root)
    meta = {}
    previous, streak = None, 0
    captions = {c["start_frame"]: c["text"] for c in stage.get("captions", [])}
    from manifest_drive import direct_drive
    block_walks(stage, library, captions)
    for shot in stage["shots"]:
        if direct_drive(stage, shot, library, captions.get(shot["start_frame"], "")):
            previous = None
            continue
        scene = shot["scene_id"]
        mounted = {e.get("actor") for e in shot.get("events", []) if e.get("op") == "vehicle_mount"}
        for actor in shot["actors"]:
            if actor["id"] not in mounted:
                continue
            path = library/"characters"/stage["cast"][actor["id"]]["char_id"]/"character.json"
            actions = json.loads(path.read_text(encoding="utf8"))["actions"]
            for track in actor["tracks"]:
                if track["action"] == "sit" and "sit" not in actions and "crouch_cover" in actions:
                    track.update(action="crouch_cover", rate=0)
        if scene != previous:
            previous, streak = scene, 0
        streak += 1
        cam = shot["camera"]["landscape"]
        if (shot.get("coverage") or shot.get("is_credits") or shot.get("camera_locked")
                or shot.get("drive_fpv") or set(cam) - {"x","y","zoom","follow","follow_from"}):
            continue
        actors = {a["id"]: a["tracks"] for a in shot["actors"] if a.get("tracks")}
        lead = cam.get("follow")
        if lead not in actors or not all(len(t)==1 and t[0]["action"]=="idle" and
                                        t[0]["from"]==t[0]["to"] for t in actors.values()):
            continue
        if shot["end_frame"]-shot["start_frame"] < 48:
            continue
        path = library/"scenes"/scene/"scene.json"
        if path not in meta:
            meta[path] = json.loads(path.read_text(encoding="utf8"))
        width, height = meta[path]["size"]
        text = captions.get(shot["start_frame"], "")
        lead = perform(stage, shot, actors, lead, text, library, meta)
        xs = [t[0]["from"][0] for t in actors.values()]
        x,y = actors[lead][0]["from"]
        # Keep the master view on arrival, then alternate reaction and context.
        tight = streak > 1 and streak % 4 in (2,0) and 78 <= y <= height-6
        if tight and streak % 4 == 0 and len(actors)>1 and not shot.get("performance_cue"):
            lead = next(n for n in actors if n != lead)
            x,y = actors[lead][0]["from"]
        span = 160 if tight else 320
        center = x if tight else (min(xs)+max(xs))//2
        left = max(0,min(width-span,center-span//2))
        top = max(0,min(height-(90 if tight else 180),y-(79 if tight else 148)))
        view = {"x":left,"y":top,"zoom":2 if tight else 1}
        if width>span and streak>1:
            to = max(0,min(width-span,left+(12 if streak%4 in (1,2) else -12)))
            if to != left:
                view.update(pan_from=[left,top],pan_to=[to,top])
        shot["camera"]["landscape"] = view
        if tight:
            shot["shot_type"] = "closeup_focus"
        shot["coverage"] = {"purpose":"reaction" if tight else "context","subjects":[lead] if tight else list(actors)}
    from map_direction import apply_map_scale
    apply_map_scale(stage, library)
    return repair_stage(stage, {}, library)

def perform(stage, shot, actors, lead, text, library, meta):
    """Prefer a named subject over camera follow. Never put words in a listener's mouth."""
    if shot.get("events"):
        return lead
    names = {}
    for key in actors:
        cast = stage["cast"][key]
        for label in (cast.get("display_name"), cast.get("name"), key):
            if label and label in text:
                names[label] = key
    subject = names[min(names, key=text.index)] if names else lead
    speech = re.search("问道|答应|说|喊道|提醒|告诉|回应了|催促|催所有|said|asked", text)
    gesture = re.search("摊在|收起|调低|推开|敲回|放到|压低|折好|交给|别回|拧动|按下", text)
    scan = re.search("听|看|望|响|盯|发现|检查|转|视线|辨认|察|盼|信号|传来|脚印|认出|确认|现身|遮住|挡住|动了一下|亮起|熄灭|停步|找到了|找到|路牌|划痕|断成|look|watch",text)
    if not any((speech,gesture,scan)):
        return lead
    fps = stage["fps"]
    for name in sorted(actors, key=lambda n:n != subject):
        tracks = actors[name]
        base = tracks[0]
        if base.get("scale",1)!=1 or any(p.get("holder")==name and p.get("state")!="off"
                                         for p in shot.get("props",[])):
            continue
        char = library/"characters"/stage["cast"][name]["char_id"]/"character.json"
        if char not in meta:
            meta[char] = json.loads(char.read_text(encoding="utf8"))
        actions = meta[char]["actions"]
        action = ("talk" if speech else "use" if gesture else "look_around") if name == subject else "look_around"
        if action not in actions or "side" not in actions[action]["directions"]:
            continue
        spec = actions[action]
        duration = round(fps*spec["frames"]/max(1,spec["fps"]))
        start = base["start_frame"] + round(fps*(.36 if name == subject else .82))
        end = min(base["end_frame"]-round(.32*fps), start+duration)
        if end-start < max(8,duration/1.65):
            continue
        tracks[:] = [{**base,"end_frame":start},{**base,"start_frame":start,"end_frame":end,
                     "dir":"side","action":action,"rate":duration/(end-start)},{**base,"start_frame":end}]
        shot["performance_cue"] = {"actor":name,"action":action}
        return name
    return lead


def block_walks(stage, library, captions):
    """Move an idle group through a continuous scene and preserve its marks across cuts."""
    from itertools import groupby
    fps = stage["fps"]
    for scene, group in groupby(stage["shots"], key=lambda q:q["scene_id"]):
        shots = list(group)
        lines = [captions.get(q["start_frame"],"") for q in shots]
        moves = [i for i,t in enumerate(lines) if re.search("两人.*穿过|他们绕过|他们回到车旁|两人步行",t)]
        if not moves or any(q.get("is_credits") for q in shots[moves[0]:]):
            continue
        path = library/"scenes"/scene/"scene.json"
        data = json.loads(path.read_text(encoding="utf8"))
        low, high = data.get("walk_x",[0,data["size"][0]])
        tail = shots[moves[0]:]
        def marks(q):
            if (q.get("camera_locked") or q.get("coverage") or q.get("events") or q.get("drive_fpv")
                    or set(q["camera"]["landscape"]) - {"x","y","zoom","follow","follow_from"}
                    or any(p.get("at") for p in q.get("props",[]))):
                return {}
            return {a["id"]:a["tracks"][0]["from"] for a in q["actors"]
                    if len(a["tracks"])==1 and a["tracks"][0]["action"]=="idle"
                    and a["tracks"][0]["from"]==a["tracks"][0]["to"]}
        initial = marks(tail[0])
        if len(initial)!=2 or any(len(q["actors"])!=2 or marks(q)!=initial for q in tail):
            continue
        if any(not low <= x <= high for x,y in initial.values()):
            continue
        if any("walk" not in json.loads((library/"characters"/stage["cast"][n]["char_id"]/"character.json").read_text(encoding="utf8"))["actions"] for n in initial):
            continue
        offset = 0
        for i in range(moves[0],len(shots)):
            q = shots[i]
            start,end = q["start_frame"],q["end_frame"]
            delta = 0
            if i in moves and end-start >= fps*3:
                delta = -offset if "回到" in lines[i] else min(96,high-32-max(v[0] for v in initial.values())-offset)
                if (delta < 0 and "回到" not in lines[i]) or abs(delta)<40:
                    delta = 0
            for a in q["actors"]:
                name = a["id"]
                base = a["tracks"][0]
                x,y = initial[name]
                pos = [x+offset,y]
                dest = [x+offset+delta,y]
                base.update({"from":pos,"to":pos})
                for key,point in (("input_world_snapshot",pos),("exit_world_snapshot",dest)):
                    state = q.get(key,{}).get("actors",{}).get(name)
                    if state:
                        state["x"] = point[0]
                if delta:
                    step = start+round(fps*(.28 if (x==max(v[0] for v in initial.values()))==(delta>0) else .48))
                    stop = min(end-5,step+round(fps*abs(delta)/46))
                    a["tracks"] = [{**base,"end_frame":step},
                        {**base,"action":"walk","start_frame":step,"end_frame":stop,"dir":"side",
                         "facing":1 if delta>0 else -1,"to":dest},
                        {**base,"start_frame":stop,"from":dest,"to":dest}]
            if delta:
                center = sum(v[0] for v in initial.values())//2+offset
                left = lambda c:max(0,min(data["size"][0]-320,c-160))
                top = max(0,min(data["size"][1]-180,max(v[1] for v in initial.values())-144))
                q["camera"]["landscape"] = dict(x=left(center),y=top,zoom=1,
                    pan_from=[left(center),top],pan_to=[left(center+delta),top])
                q["coverage"] = dict(purpose="context",subjects=list(initial))
            offset += delta
