import json
from manifest_direction import block_walks, perform


def fixture(tmp_path):
    stage = dict(fps=24,cast={},shots=[])
    for name in ("alpha","beta"):
        stage["cast"][name] = dict(char_id=name)
        dest = tmp_path/"characters"/name
        dest.mkdir(parents=True)
        spec = dict(frames=10,fps=5,directions={"side":{}})
        (dest/"character.json").write_text(json.dumps(dict(actions=dict(walk=spec,talk=spec,look_around=spec))))
    scene = tmp_path/"scenes"/"street"
    scene.mkdir(parents=True)
    (scene/"scene.json").write_text(json.dumps(dict(size=[640,320],walk_x=[24,616])))
    for i in range(3):
        actors = []
        for name,x in zip(stage["cast"],(180,260)):
            track = {"start_frame":120*i,"end_frame":120*i+120,"action":"idle","from":[x,298],"to":[x,298]}
            actors.append(dict(id=name,tracks=[track]))
        stage["shots"].append(dict(scene_id="street",actors=actors,camera={"landscape":{}},start_frame=120*i,end_frame=120*i+120))
    return stage


def test_speaker_and_props(tmp_path):
    stage = fixture(tmp_path)
    shot = stage["shots"][0]
    shot["props"] = [dict(id="car",at=[270,298]),dict(id="lamp",holder="beta",state="off")]
    actors = {a["id"]:a["tracks"] for a in shot["actors"]}
    assert perform(stage,shot,actors,"alpha","beta said hello",tmp_path,{}) == "beta"
    assert actors["beta"][1]["action"]=="talk"
    assert len(actors["alpha"])==1
    assert sum(t["end_frame"]-t["start_frame"] for t in actors["beta"])==120


def test_group_returns_without_teleport(tmp_path):
    stage = fixture(tmp_path)
    block_walks(stage,tmp_path,{0:"两人步行",240:"他们回到车旁"})
    for trip in zip(*(q["actors"] for q in stage["shots"])):
        a,b,c = [actor["tracks"] for actor in trip]
        assert a[1]["action"]=="walk" and a[1]["to"]!=a[1]["from"]
        assert a[-1]["to"]==b[0]["from"]==c[0]["from"]
        assert c[-1]["to"]==a[0]["from"]


def test_locked_shot_prevents_displacement(tmp_path):
    stage = fixture(tmp_path)
    stage["shots"][1]["camera_locked"]=True
    block_walks(stage,tmp_path,{0:"两人步行"})
    assert all(len(a["tracks"])==1 for q in stage["shots"] for a in q["actors"])
