import numpy as np
from action_direction import schedule,cockpit,escape,insert_audio,DEPOT

def stage():
    return dict(fps=24,cast={"p0":{"char_id":"apoc_survivor_v3"}},
                shots=[dict(scene_id=DEPOT,actors=[],end_frame=120)],captions=[])

def test_conditional_inserts():
    s=stage()
    assert schedule(s,"两人听海")==[]
    assert schedule(s,"被感染者追赶，驾车离开")==[(0,"escape",84),(120,"drive",120)]
    s["captions"]=[dict(start_frame=110,end_frame=132)]
    assert schedule(s,"驾车离开")==[]
    s["cast"]={}
    assert schedule(s,"冲出尸潮")==[]

def test_audio_alignment():
    audio=np.zeros(6*48000)
    audio[48000]=11
    audio[264000]=15
    out=insert_audio(audio,schedule(stage(),"冲出尸潮，开车离开"),24,48000)
    assert len(out)==int(14.5*48000)
    assert out[216000]==11 and out[672000]==15

def test_motion():
    assert cockpit(0).tobytes()!=cockpit(1).tobytes()
    assert escape(1.3).width<escape(0).width


def test_negation_and_parked_vehicle():
    assert schedule(stage(),"没有感染者追赶，他们没开车，越野车停在门外。")==[]
    assert schedule(stage(),"没有开车，后来决定驾车绕行。")==[(120,"drive",120)]


def test_real_audio_overhang(tmp_path):
    import wave
    from continuity import direction
    s=stage()
    with wave.open(str(tmp_path/"talk.wav"),"wb") as w:
        w.setparams((1,2,8000,0,"NONE",""))
        w.writeframes(bytes(16000))
    s["audio_tracks"]=[dict(file="talk.wav",role="speech",start_ms=4500)]
    events=schedule(s,"驾车离开")
    direction(s,events,"驾车离开",tmp_path)
    assert events==[]


def test_subtitle_clock(tmp_path):
    from continuity import write_timeline
    s=stage()
    s["captions"]=[dict(kind="dialogue",start_frame=120,end_frame=144,speaker="甲",text="走吧")]
    write_timeline(tmp_path,"clip",s,[(0,"escape",84),(120,"drive",120)])
    assert "00:00:13,500 --> 00:00:14,500" in (tmp_path/"clip.zh.srt").read_text("utf-8-sig")


def test_short_pause_no_board(tmp_path):
    from continuity import direction
    s=stage()
    s["audio_tracks"]=[]
    s["shots"][0]["start_frame"]=96
    s["shots"].insert(0,dict(scene_id="apoc_highway_outpost",start_frame=0,end_frame=96))
    s["captions"]=[dict(kind="dialogue",start_frame=3,end_frame=80,text="我们走")]
    cuts=direction(s,schedule(s,"驾车离开"),"驾车离开",tmp_path)
    assert "board" not in cuts
