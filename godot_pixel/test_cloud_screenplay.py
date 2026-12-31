import io
import json
from types import SimpleNamespace
from contextlib import nullcontext
import pytest
import auto_episode as ae
import auto_plan
import cloud_screenplay as cloud
import local_credentials as vault


def example():
    return dict(title="雨灯",A="小明",B="老周",theme="urban",
                scenes=[dict(location="教室",mood="quiet",beats=[
                    dict(actor=k,action="say",line=w) for k,w in zip("ABA",["灯呢？","在窗边。","找到了。"])])])


@pytest.mark.parametrize("provider",["modelhub","siliconflow","gemini"])
def test_request(provider,monkeypatch):
    def send(req,timeout):
        assert "siliconflow.cn" not in req.full_url
        if provider in ("modelhub","siliconflow"):
            assert req.full_url.startswith("https://modelhub.hero-30b.workers.dev/v1/chat/completions")
        assert "dummy" not in req.full_url and b"dummy" not in req.data
        assert any("dummy" in v for _,v in req.header_items())
        raw=json.dumps(example())
        obj=({"choices":[{"message":{"content":raw}}]} if provider in ("modelhub","siliconflow") else
             {"candidates":[{"content":{"parts":[{"text":raw}]}}]})
        return io.BytesIO(json.dumps(obj).encode())
    monkeypatch.setattr(cloud,"planner_key",lambda p:"dummy")
    monkeypatch.setattr(cloud.urllib.request,"build_opener",lambda *a:SimpleNamespace(open=send))
    assert auto_plan.plan("找灯",1,cloud.MODELS[provider],12,endpoint=provider)==example()


def test_invalid_schema():
    doc=example()
    doc["scenes"][0]["beats"][0]["actor"]="C"
    with pytest.raises(ValueError):
        cloud.validate(doc,auto_plan.schema(1))


def test_no_cursor(monkeypatch):
    monkeypatch.delenv("MODELHUB_API_KEY",raising=False)
    monkeypatch.setenv("SILICONFLOW_API_KEY","sk-retired-ignored")
    monkeypatch.setattr(vault,"_env_file_value",lambda name:None)
    monkeypatch.setattr(vault,"read_keys",lambda:dict(sf1="invalid",cursor="sk-test"))
    assert vault.planner_key("modelhub") is None
    assert vault.planner_key("siliconflow") is None


def test_fallback(tmp_path,monkeypatch):
    args=SimpleNamespace(model="local",provider="gemini",cloud_model=None,scenes=1,port=0,seed=3)
    monkeypatch.setattr(ae,"planner",lambda *a:nullcontext("local"))
    monkeypatch.setattr(ae,"preflight",lambda *a:({},[],0))
    monkeypatch.setattr(ae,"review",lambda *a:[])
    def fake(*a,**kwargs):
        if kwargs.get("endpoint")=="gemini":
            raise RuntimeError("offline")
        return example()
    monkeypatch.setattr(ae,"plan",fake)
    history=[]
    ae.generate(args,"找灯",tmp_path,history)
    assert history[0]["fallback"]=="local"
    assert json.loads((tmp_path/"planner.json").read_text())["provider"]=="local"


def test_cliffhanger_rejected_and_partial_reveal_repaired():
    doc=example()
    brief="原来旧广播一直在循环播放撤离前的最后一段录音。"
    beat=doc["scenes"][0]["beats"][-1]
    beat["line"]="声音就在我们身后！"
    assert not ae.restore_reveal(doc,brief)
    with pytest.raises(ValueError,match="结尾"):
        ae.check_story(doc,brief,1)
    beat["line"]="原来旧广播一直在循环。"
    assert ae.restore_reveal(doc,brief)
    assert beat["line"]==brief
    ae.check_story(doc,brief,1)
    assert not ae.restore_reveal(doc,brief)


def test_free_pool_isolated(monkeypatch):
    monkeypatch.delenv("MODELHUB_API_KEY",raising=False)
    monkeypatch.setenv("SILICONFLOW_API_KEY","sk-retired-ignored")
    monkeypatch.setattr(vault,"_env_file_value",lambda name:None)
    monkeypatch.setattr(vault,"read_keys",lambda:dict(sf2="sk-old",sf3="sk-cursor",sf4="sk-other",modelhub="sk-mh-vault"))
    assert vault.planner_key("modelhub")=="sk-mh-vault"
    assert vault.planner_key("siliconflow")=="sk-mh-vault"


@pytest.mark.parametrize("provider,model",[("modelhub","Pro/Qwen/Qwen2.5-7B-Instruct"),
    ("siliconflow","Qwen/Qwen2.5-7B-Instruct"),("gemini","other"),("fal","other")])
def test_denied_model_never_reads_key(monkeypatch,provider,model):
    monkeypatch.setattr(cloud,"planner_key",lambda p:pytest.fail("credential accessed"))
    with pytest.raises(ValueError):
        cloud.request_script(provider,model,"",{})
