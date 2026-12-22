from contextlib import nullcontext
from types import SimpleNamespace
import json
import pytest
import auto_episode as ae


def story(line="你还记得吗？"):
    return dict(title="回声",theme="urban",A="小叶",B="阿明",scenes=[
        dict(location="教室",mood="quiet",beats=[
            dict(actor="A",action="say",line=line),
            dict(actor="B",action="say",line="记得。")])])


def test_ending():
    doc=story()
    for _ in range(2):
        ae.check_story(doc,"最后小叶喊回来。",1)
    assert len(doc["scenes"][0]["beats"])==3
    assert doc["scenes"][0]["beats"][-1]==dict(actor="A",line="回来！",action="say")


@pytest.mark.parametrize("line",["十年后的约定","他已经去世了"])
def test_wrong_fact(line):
    with pytest.raises(ValueError):
        ae.check_story(story(line),"十年前的约定",1)


def test_retry(monkeypatch,tmp_path):
    seen=[]
    def fake(brief,count,model,seed,feedback,endpoint):
        seen.append(feedback)
        return story("十年后" if not feedback else "十年前")
    monkeypatch.setattr(ae,"planner",lambda *a:nullcontext("local"))
    monkeypatch.setattr(ae,"plan",fake)
    monkeypatch.setattr(ae,"review",lambda *a:[])
    monkeypatch.setattr(ae,"preflight",lambda *a:({},[],0))
    args=SimpleNamespace(port=0,model="stub",seed=10,scenes=1)
    ae.generate(args,"十年前",tmp_path,[])
    assert len(seen)==2 and "时间方向" in seen[1]
    assert json.loads((tmp_path/"attempts.json").read_text("utf8"))[0]["draft"]==0


def test_missing(tmp_path):
    with pytest.raises(ValueError,match="缺少场景"):
        ae.run(None,"月球基地",tmp_path,[])
    assert (tmp_path/"missing_assets.json").exists()


def test_map_after_hook():
    doc=story()
    doc.update(theme="ming",A="陈舟",B="宋伯")
    doc["scenes"][0]["location"]="城门"
    doc["scenes"].append(dict(location="码头",mood="quiet",beats=[
        dict(actor="A",action="say",line="我们到了。"),
        dict(actor="B",action="say",line="看灯。")]))
    play,_=ae.storyboard(doc,"明代雨夜，书生陈舟和船夫宋伯。")
    assert [s["type"] for s in play["sequences"]]==["scene","vista","scene"]
    assert play["sequences"][1]["time"]=="night"
    assert play["sequences"][0]["beats"][2]["do"]=="walk"
    assert play["cast"]["p1"]["char"]=="ming_ferryman_r2"


def test_invented_date():
    with pytest.raises(ValueError,match="日期"):
        ae.check_story(story("去年10月23日"),"十年前",1)


def test_missing_voice_no_external_fallback(tmp_path,monkeypatch):
    monkeypatch.setattr(ae,"generate",lambda *a:(story(), {}, [],0))
    monkeypatch.setattr(ae.sp.voice_lines,"resolve_speak_engine",lambda *a:"edge")
    with pytest.raises(RuntimeError,match="MOSS"):
        ae.run(SimpleNamespace(plan_only=False,resume=False),"回家",tmp_path,[])



def test_negated_quote():
    with pytest.raises(ValueError,match="否定"):
        ae.check_story(story("你没写‘今天要陪父亲听海’。"),"信的内容是今天要陪父亲听海。",1)


def test_ending_must_be_spoken():
    doc=story()
    doc["scenes"][0]["beats"][-1]["line"]="你明天回来。"
    ae.check_story(doc,"最后阿明喊回来。",1)
    assert doc["scenes"][0]["beats"][-1]["line"]=="回来！"


def test_rerender_frozen(tmp_path,monkeypatch):
    import qc.stage_visibility as visibility
    monkeypatch.setattr(ae,"generate",lambda *a:(story(),{},[],0))
    monkeypatch.setattr(ae,"storyboard",lambda d,b,v:({"variant":v},[]))
    monkeypatch.setattr(ae.sp.voice_lines,"resolve_speak_engine",lambda *a:"moss")
    path=tmp_path/"stage.json"
    ae.save(path,dict(performance_gate=dict(blockers=[]),library="test"))
    monkeypatch.setattr(ae.sp,"direct",lambda *a,**kw:(path,dict(voice="moss",lines=2)))
    monkeypatch.setattr(visibility,"check_stage_visibility",lambda *a:dict(blockers=[]))
    monkeypatch.setattr(ae.sp,"find_ffmpeg",lambda:"ffmpeg")
    monkeypatch.setattr(ae.sp,"find_godot",lambda:"godot")
    monkeypatch.setattr(ae.sp,"render",lambda *a,**kw:ae.save(a[5],dict(ok=True)))
    reports=iter([dict(ok=False,blockers=[dict(code="frozen_shot")]),dict(ok=True,frames_ok=True)])
    monkeypatch.setattr(ae.sp,"audit_rendered_video",lambda *a:next(reports))
    monkeypatch.setattr(ae.sp,"audio_report",lambda *a:dict(has_audio=True))
    result=ae.run(SimpleNamespace(plan_only=False,resume=False),"回家",tmp_path,[])
    assert result["variant"]==1
    assert (tmp_path/"freeze0.json").exists()
