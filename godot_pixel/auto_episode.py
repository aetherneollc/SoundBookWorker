"""From a short Chinese synopsis to a voiced, checked landscape episode."""
import argparse
import hashlib
import re
import json
import os
import shutil
import socket
import subprocess
import time
import urllib.request
from contextlib import contextmanager
from pathlib import Path

from auto_catalog import catalog, choose
from auto_plan import plan, review, ground_scenes
import screenplay as sp

ROOT=Path(__file__).resolve().parent
LIB=ROOT/"library"


def save(path, value):
    temp=path.with_suffix(".tmp")
    temp.write_text(json.dumps(value,ensure_ascii=False,indent=2),encoding="utf8")
    temp.replace(path)


def online(endpoint):
    try:
        with urllib.request.urlopen(endpoint+"/api/tags",timeout=1) as r:
            return json.load(r)["models"]
    except (OSError,KeyError,ValueError):
        return None


@contextmanager
def planner(out,port,model):
    endpoint=f"http://127.0.0.1:{port}"
    proc=None
    log=None
    try:
        models=online(endpoint)
        if models is None:
            if not shutil.which("ollama"):
                raise RuntimeError("未安装 Ollama，无法从梗概编剧")
            with socket.socket() as sock:
                sock.bind(("127.0.0.1",0))
                port=sock.getsockname()[1]
            endpoint=f"http://127.0.0.1:{port}"
            log=(out/"ollama.log").open("ab")
            env=dict(os.environ,OLLAMA_HOST=f"127.0.0.1:{port}",OLLAMA_NO_CLOUD="1",OLLAMA_NOPRUNE="1")
            proc=subprocess.Popen(["ollama","serve"],stdout=log,stderr=subprocess.STDOUT,env=env,
                                  creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
            for _ in range(60):
                time.sleep(.5)
                models=online(endpoint)
                if models is not None or proc.poll() is not None:
                    break
        if models is None:
            raise RuntimeError("本机 Ollama 启动失败，详见 ollama.log")
        if not any(m.get("name")==model for m in models):
            raise RuntimeError(f"缺少本地模型 {model}")
        yield endpoint
    finally:
        if proc and proc.poll() is None:
            proc.terminate()
            try:proc.wait(timeout=8)
            except subprocess.TimeoutExpired:proc.kill()
        if log:log.close()


def storyboard(doc,brief,variant=0):
    scenes=doc["scenes"]
    if not scenes or not doc["title"].strip():
        raise ValueError("缺少片名或场次")
    locations=[x["location"] for x in scenes]
    selected=choose(LIB,brief,doc["theme"],[doc["A"],doc["B"]],locations)
    cast=selected["cast"]
    assets=catalog(LIB)
    actions={k:assets["characters"][a["char"]]["actions"] for k,a in cast.items()}
    sequences=[]
    seen=set()
    warnings=list(selected["warnings"])
    for si,(scene,place) in enumerate(zip(scenes,selected["places"])):
        meta=json.loads((LIB/"scenes"/place/"scene.json").read_text("utf8"))
        w=meta["size"][0]
        sep=(134,166,110)[variant]
        center=w//2
        x=[center-sep//2,center+sep//2]
        beats=[dict(do="present",who="p"+str(k),at=x[k]/w,facing=["right","left"][k]) for k in range(2)]
        if {b["actor"] for b in scene["beats"]}!={"A","B"}:
            raise ValueError(f"第{si+1}场需要两人的对白")
        for j,b in enumerate(scene["beats"]):
            k=["A","B"].index(b["actor"])
            who,other=f"p{k}",f"p{1-k}"
            words=b["line"].strip().strip("“”")
            if not words or len(words)>48 or sp._spoken(words) in seen:
                raise ValueError(f"对白过长、为空或重复 {words}")
            seen.add(sp._spoken(words))
            action=b["action"]
            if j==0 and variant!=2 and "walk" in actions[who] and not any(t["action"]=="approach" for t in scene["beats"]):
                action="approach"
            if variant==1 and j in (0,1) and "walk" in actions[who]:
                action="approach"
            beat=dict(do="say",who=who,line=words,mood=scene["mood"])
            if action in ("approach","leave_side"):
                by=(1 if k==0 else -1)*(1 if action=="approach" else -1)*36
                goal=x[k]+by
                if 74<=abs(goal-x[1-k])<=205 and 48<=goal<=w-48:
                    beat.update(do="walk",by=by,pace="walk",mood="quiet")
                    x[k]=goal
            elif action in ("look","turn","use") and variant!=2:
                act="use" if action=="use" else "look"
                if ("use" if act=="use" else "look_around") in actions[who]:
                    beat.update(do="act",act=act)
            if beat["do"]=="say":
                if action!="say":
                    warnings.append(f"第{si+1}场第{j+1}句 {action} 改为对话")
                beat["wide"]=j==0 or variant==1
                if "look_around" in actions[other] and j%2==0 and variant!=2:
                    beat["meanwhile"]={other:"look"}
            beats.append(beat)
        sequences.append(dict(type="scene",place=place,beats=beats))
        # Establish geography after the hook, once, only for mapped locations.
        maps={"ming_city_wall_rain":"iso_ming_walled_city","apoc_highway_outpost":"iso_wasteland_stronghold"}
        if si==0 and len(scenes)>1 and place in maps and selected["places"][1]!=place and variant!=2:
            sequences.append(dict(type="vista",map=maps[place],time="night" if re.search("夜|晚上|每晚",brief) else "day",weather=["rain"] if "雨" in scene["location"] or "雨夜" in brief else []))
    return dict(screenplay_version=1,language="zh",title=doc["title"],theme=doc["theme"],
                cast=cast,sequences=sequences,narration="selective",gore=False,end_card={"text":"完"}),warnings


def preflight(doc,brief,out,history):
    for variant in range(3):
        try:
            play,warnings=storyboard(doc,brief,variant)
            path,summary=sp.direct(play,out/"layout",voice="none")
            stage=json.loads(path.read_text("utf8"))
            blockers=stage["performance_gate"]["blockers"]
            if blockers:raise ValueError(str(blockers[:2]))
            return play,warnings,variant
        except (ValueError,RuntimeError,AssertionError) as error:
            history.append(dict(variant=variant,reason=str(error)[:650]))
            save(out/"attempts.json",history)
    raise ValueError(history[-1]["reason"])



def restore_reveal(doc,brief):
    """Keep an explicit short reveal when a draft paraphrases away its key detail."""
    match=re.search(r"原来([^。！？；，]{6,29})[。！？]?$",brief)
    if not match or any(doc[k] in match[1] for k in ("A","B")):
        return False
    fact=match[1]
    beats=doc["scenes"][-1]["beats"]
    if any(fact in b["line"] for b in beats):
        return False
    for b in reversed(beats):
        if b["line"].startswith("原来") and any(fact[i:i+3] in b["line"] for i in range(len(fact)-2)):
            b["line"]="原来"+fact+"。"
            return True
    return False


def check_story(doc, brief, count):
    if len(doc["scenes"]) != count or doc["A"].strip()==doc["B"].strip():
        raise ValueError("核对场次数与两位不同主角")
    # Preserve the supplied reveal even when the model prefers a cliffhanger.
    reveal=re.split(r"原来|真相是|最后发现|最终发现|最后揭示",brief)
    if len(reveal)>1:
        final="".join(b["line"] for b in doc["scenes"][-1]["beats"])
        fact=reveal[-1].split("。")[0]
        if len(fact)>=6 and not any(fact[i:i+2] in final for i in range(len(fact)-1)) and not ("录音" in fact and "回放" in final):
            raise ValueError("结尾没有兑现原文："+fact)
        for group in (("录音","录下","录的","录制","回放"),("循环","重复","反复","一遍遍","一遍又一遍","重播"),("平安","安全","没事","安好"),("父亲","爸爸","爹","爸"),("母亲","妈妈","娘","妈")):
            if group[0] in fact and not any(word in final for word in group):
                raise ValueError("结局缺少关键信息："+group[0])
    for theme,pattern in [("ming","明代|南明"),("urban","现代都市|现代亲情"),("apocalypse","末日废土|废土故事")]:
        if re.search(pattern,brief) and theme!=doc["theme"]:
            raise ValueError("题材与梗概不符")
    for scene in doc["scenes"]:
        for beat in scene["beats"]:
            for quote in re.findall(r"(?:没有|没|未)(?:写过|写下|写|提到|说过|说)[“‘「]([^”’」]{4,})[”’」]",beat["line"]):
                if quote in brief and not re.search(r"(没|未)[^，。]{0,6}"+re.escape(quote),brief):
                    raise ValueError(f"不要否定梗概中的原话 {quote}")
            for date in re.findall(r"去年|前年|明年|[0-9]+[年月日号]",beat["line"]):
                if date not in brief:
                    raise ValueError("梗概未指定日期，请删除 "+date)
            if re.search("骨灰|病逝|过世|去世|死了|已故|遇难|下葬|冻死",beat["line"]) and not re.search("死|亡|葬|骨灰|逝|已故|遇难",brief):
                raise ValueError("不能擅自添加死亡情节")
            for period,direction in re.findall(r"([一二三四五六七八九十百零两0-9]+个?[年月天周])(前|后)",beat["line"]):
                opposite="前" if direction=="后" else "后"
                if period+opposite in brief and period+direction not in brief:
                    raise ValueError(f"时间方向冲突，梗概中是{period}{opposite}，禁止写成{period}{direction}")
    for key in ("A","B"):
        name=doc[key].strip()
        if not name or (key+"是" in brief and name not in brief.split(key+"是",1)[1].split("，")[0].split("。")[0]):
            raise ValueError(f"{key}的姓名必须沿用梗概")
        for scene in doc["scenes"]:
            for b in scene["beats"]:
                if b["actor"]==key:
                    if b["line"].startswith(name) and len(name)>1 and b["line"][len(name):len(name)+1] not in "，：！":
                        raise ValueError("禁止用第三人称说自己的姓名 "+name)
                    b["line"]=re.sub("^"+re.escape(name)+r"[，,！](?=你|您)", "", b["line"])
        # Kinship gives an explicit owner for otherwise ambiguous first-person references.
        for relation,aliases in [("父亲","爸|父亲|爹"),("母亲","妈|母亲|娘")]:
            if re.search(re.escape(name)+r"(?:就是|是)"+relation,brief):
                for scene in doc["scenes"]:
                    for beat in scene["beats"]:
                        if beat["actor"]==key:
                            beat["line"]=re.sub(r"我(?=("+aliases+r"))","你",beat["line"])
        match=re.search("最后"+re.escape(name)+r"(?:喊道|喊|说出|说道|说)[：:， ]?[“「]?([^”」。！？]{1,26})", brief)
        if match:
            beats=doc["scenes"][-1]["beats"]
            line=match[1]
            if beats[-1]["actor"]!=key or sp._spoken(line)!=sp._spoken(beats[-1]["line"]):
                beats.append(dict(actor=key,action="say",line=line+"！"))


def generate(args,brief,out,history):
    feedback=""
    provider=getattr(args,"provider","local")
    if provider!="local":
        from cloud_screenplay import MODELS
        remote=args.cloud_model or MODELS[provider]
        try:
            doc=plan(brief,args.scenes,remote,args.seed,endpoint=provider)
            save(out/"cloud_draft.json",doc)
            check_story(doc,brief,args.scenes)
            play,warnings,v=preflight(doc,brief,out,history)
            save(out/"plan.json",doc)
            save(out/"planner.json",dict(provider=provider,model=remote))
            return doc,play,warnings,v
        except (RuntimeError,ValueError,KeyError,IndexError) as exc:
            history.append(dict(provider=provider,reason=str(exc)[:300],fallback="local"))
            save(out/"attempts.json",history)
    save(out/"planner.json",dict(provider="local",model=args.model))
    with planner(out,args.port,args.model) as endpoint:
        for i in range(3):
            try:
                doc=plan(brief,args.scenes,args.model,args.seed+i,feedback,endpoint)
                save(out/f"draft{i}.json",doc)
                grounded=ground_scenes(doc,brief,args.model,args.seed+i,endpoint,feedback)
                changes=review(doc,brief,args.model,args.seed+i,endpoint) if not grounded else []
                save(out/f"review{i}.json",changes)
                if restore_reveal(doc,brief):
                    history.append(dict(draft=i,repair="保留梗概中的原文揭示"))
                    save(out/"attempts.json",history)
                save(out/f"candidate{i}.json",doc)
                check_story(doc,brief,args.scenes)
                play,warnings,v=preflight(doc,brief,out,history)
                save(out/"plan.json",doc)
                return doc,play,warnings,v
            except (KeyError,IndexError,ValueError) as exc:
                feedback="上次失败，请重写并修正："+str(exc)[:400]
                history.append(dict(draft=i,reason=feedback))
                save(out/"attempts.json",history)
    raise RuntimeError(feedback)


def run(args,brief,out,history):
    gap=re.search("空间站|月球基地|星际飞船|海底基地|火星基地|太空舱",brief)
    if gap and not any(gap[0] in m["title"] for m in catalog(LIB)["scenes"].values()):
        save(out/"missing_assets.json",dict(locations=[gap[0]]))
        raise ValueError("缺少场景素材 "+gap[0])
    if args.resume:
        doc=json.loads((out/"plan.json").read_text("utf8"))
        check_story(doc,brief,args.scenes)
        play,warnings,v=preflight(doc,brief,out,history)
    else:
        doc,play,warnings,v=generate(args,brief,out,history)
    save(out/"screenplay.json",play)
    result=dict(title=doc["title"],warnings=warnings,variant=v,status="planned")
    if args.plan_only:
        return result
    if sp.voice_lines.resolve_speak_engine("moss")!="moss":
        raise RuntimeError("请安装本地 MOSS-TTS-Nano 或设置 MOSS_REPO")
    from qc.stage_visibility import check_stage_visibility
    for variant in [v]+[i for i in range(3) if i!=v]:
        try:
            play,warnings=storyboard(doc,brief,variant)
            path,summary=sp.direct(play,out,voice="moss")
            stage=json.loads(path.read_text("utf8"))
            blockers=stage["performance_gate"]["blockers"]+check_stage_visibility(stage,out/stage["library"])["blockers"]
            if blockers:
                raise ValueError(str(blockers[:2]))
            if summary["voice"]!="moss" or summary["lines"]!=sum(len(s["beats"]) for s in doc["scenes"]):
                raise RuntimeError(str(summary))
            save(out/"screenplay.json",play)
            if getattr(args,"offline_preview",False):
                from offline_preview import render
                movie=render(out)
                qc=json.loads((out/(Path(movie).stem+"_qc.json")).read_text("utf8"))
                summary.update(frames=qc["frames"],seconds=round(qc["frames"]/qc["fps"],2))
                result.update(summary,status="preview",warnings=warnings,variant=variant,video=movie)
                return result
            video=out/"episode.mp4"
            ff=sp.find_ffmpeg()
            qc=out/"render_qc.json"
            sp.render(path,video,"landscape",sp.find_godot(),ff,qc,output_mode="production",render_mode="pixel")
            picture=sp.audit_rendered_video(video,stage,ff)
            save(out/"picture.json",picture)
            performance=video.with_suffix(".performance.json")
            if performance.exists():
                still=json.loads(performance.read_text("utf8"))["summary"]["still_2s"]
                if still and variant==0 and v==0:
                    save(out/"still0.json",still)
                    raise ValueError("两秒低动态镜头，尝试分步进场 "+str(still))
                if still:
                    warnings.append("低动态镜头 "+str(still))
            if any(issue.get("code")=="frozen_shot" for issue in picture.get("blockers",[])):
                save(out/f"freeze{variant}.json",picture)
                raise ValueError("镜头长时间静止，重新调度")
            if not json.loads(qc.read_text("utf8"))["ok"] or not picture["ok"] or not picture["frames_ok"] or picture.get("corrupt") or picture.get("black_frames"):
                raise RuntimeError("画面检查失败，参见 picture.json 和 render_qc.json")
            break
        except (AssertionError,ValueError) as exc:
            history.append(dict(voiced_variant=variant,reason=str(exc)[:600]))
            save(out/"attempts.json",history)
    else:
        raise RuntimeError(history[-1]["reason"])
    result.update(summary,status="rendered",warnings=warnings,variant=variant,audio=sp.audio_report(ff,video))
    if not result["audio"]["has_audio"]:
        raise RuntimeError("成片音轨缺失或静音")
    return result


def main():
    p=argparse.ArgumentParser(description=__doc__)
    src=p.add_mutually_exclusive_group(required=True)
    src.add_argument("--file",type=Path)
    src.add_argument("--brief")
    p.add_argument("--scenes",type=int,choices=range(2,7),default=3)
    p.add_argument("--port",type=int,default=11434)
    p.add_argument("--seed",type=int,default=38)
    p.add_argument("--provider",choices=["local","modelhub","siliconflow","gemini"],default="local")
    p.add_argument("--cloud-model")
    p.add_argument("--model",default="qwen3:4b-instruct")
    p.add_argument("--out",type=Path)
    p.add_argument("--resume",action="store_true")
    p.add_argument("--offline-preview",action="store_true")
    p.add_argument("--plan-only",action="store_true")
    args=p.parse_args()
    brief=(args.file.read_text("utf-8-sig") if args.file else args.brief).strip()
    if not brief:
        p.error("梗概为空")
    ident=f"{brief}|{args.scenes}|{args.seed}|{args.model}"
    if args.provider!="local":
        ident+=f"|{args.provider}|{args.cloud_model}"
    job=hashlib.sha256(ident.encode()).hexdigest()[:12]
    out=(args.out or ROOT/"output"/"screenplays"/job).resolve()
    out.mkdir(parents=True,exist_ok=True)
    source=out/"brief.txt"
    if source.exists() and source.read_text("utf-8-sig").strip()!=brief:
        p.error("该目录已用于其他故事")
    source.write_text(brief,encoding="utf8")
    history=[]
    if args.resume:
        if not (out/"plan.json").exists() or json.loads((out/"result.json").read_text("utf8"))["job"]!=job:
            p.error("没有相同参数的可恢复计划")
        history=json.loads((out/"attempts.json").read_text("utf8"))
    save(out/"attempts.json",history)
    save(out/"result.json",dict(status="running",job=job))
    try:
        result=run(args,brief,out,history)
    except Exception as exc:
        save(out/"result.json",dict(status="failed",job=job,error=str(exc)))
        raise
    save(out/"result.json",dict(result,job=job))
    print(out, result)


if __name__=="__main__":
    main()
