from map_direction import apply_map_scale
import json


def test_party(tmp_path):
    sid = "iso_wasteland_stronghold"
    scene = tmp_path/"scenes"/sid
    scene.mkdir(parents=True)
    (scene/"scene.json").write_text('{"iso_battlefield":{}}')
    stage = {"shots": [], "cast": {}}
    for actor in ("a","b"):
        stage["cast"][actor] = {"char_id":actor}
        char = tmp_path/"characters"/actor
        char.mkdir(parents=True)
        (char/"character.json").write_text('{"actions":{"walk":{"directions":{"back":{}}}}}')
    for i in range(24):
        shot = dict(scene_id=sid, start_frame=i*120,end_frame=i*120+120,camera={},actors=[])
        for name,x in zip(("a","b"),(196,270)):
            track = {"from":[x,290],"to":[x,290],"action":"idle","start_frame":i*120,"end_frame":i*120+120}
            shot["actors"].append(dict(id=name,tracks=[track]))
        stage["shots"].append(shot)
    assert apply_map_scale(stage,tmp_path)==24
    assert apply_map_scale(stage,tmp_path)==0
    assert stage["shots"][0]["camera"]["landscape"]["fit"]
    assert stage["shots"][0]["actors"][0]["tracks"][1]["action"]=="walk"
    for prev,cur in zip(stage["shots"],stage["shots"][1:]):
        for a,b in zip(prev["actors"],cur["actors"]):
            assert a["tracks"][-1]["to"]==b["tracks"][0]["from"]


def test_locked(tmp_path):
    stage = {"shots":[{"scene_id":"iso_wasteland_stronghold","camera_locked":True}]}
    assert apply_map_scale(stage,tmp_path)==0


def test_map_frame_boundary():
    from render_pixel_story import _map_spans
    assert _map_spans(70,50,[[80,110]]) == [(70,10,False),(80,30,True),(110,10,False)]
    assert _map_spans(80,30,[[80,110]]) == [(80,30,True)]
    assert _map_spans(110,30,[[80,110]]) == [(110,30,False)]


def test_no_settlement_on_unrelated_map(tmp_path):
    from map_direction import activate_settlement
    s = {"shots":[{"scene_id":"iso_ming_walled_city","map_scale_applied":True}]}
    activate_settlement(s,tmp_path)
    assert "settlement_start" not in s["shots"][0]
