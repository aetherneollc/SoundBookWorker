import wave

import numpy as np

from story_inserts import cue_inserts, direct_inserts, story_cues


def make_stage(*texts):
    return dict(fps=24, audio_tracks=[], captions=[dict(text=x) for x in texts],
                shots=[dict(start_frame=72*i,end_frame=72*(i+1)) for i in range(len(texts))])


def test_inserts_opt_in_and_guards():
    s=make_stage("抽开门闩","三声短响","绿色十字","地图上的河道")
    direct_inserts(s,{})
    assert all("insert" not in q for q in s["shots"])
    s["shots"][0]["camera_locked"]=True
    s["shots"][1]["events"]=[dict(op="prop_state")]
    direct_inserts(s,dict(insert_style="wasteland"))
    assert [q.get("insert",{}).get("kind") for q in s["shots"]]==[None,None,"clinic","route"]


def test_knocks_sync_and_radio(tmp_path):
    s=make_stage("听见脚步","敲回三下","三声短响")
    direct_inserts(s,dict(insert_style="wasteland"))
    cue_inserts(s,tmp_path)
    assert [x["start_ms"] for x in s["audio_tracks"]]==[3000,6000]
    for q,t in zip(s["shots"][1:],s["audio_tracks"]):
        with wave.open(str(tmp_path/t["file"])) as w:
            data=np.frombuffer(w.readframes(w.getnframes()),dtype="<i2")
        for f in q["insert"]["pulses"]:
            assert abs(data[f*2000:(f+1)*2000]).max()>1000


def test_route_progress_and_music():
    s=make_stage("新划痕","等待","折痕恰好","打开了诊所","竟然传来")
    m=dict(insert_style="wasteland",shots=[dict(caption=c["text"]) for c in s["captions"]])
    direct_inserts(s,m)
    assert s["shots"][0]["insert"]["progress"]==s["shots"][2]["insert"]["previous"]
    assert list(story_cues(m))==["tension","tension","tension","aftermath","tension"]
