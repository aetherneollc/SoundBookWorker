"""Local, schema-constrained Chinese story planning for the pixel director."""
import json
import urllib.request

def obj(**fields):
    return dict(type="object",properties=fields,required=list(fields),additionalProperties=False)

def choices(*values):
    return dict(type="string",enum=list(values))

def array(item,lo,hi):
    return dict(type="array",items=item,minItems=lo,maxItems=hi)

def schema(count):
    text=dict(type="string",minLength=1)
    beat=obj(actor=choices("A","B"),action=choices("say","look","approach","leave_side","use","turn"),
             line=text)
    scene=obj(location=text,mood=choices("quiet","tense","urgent","aftermath"),beats=array(beat,3,4))
    return obj(title=text,theme=choices("urban","ming","apocalypse"),A=text,B=text,scenes=array(scene,count,count))

def plan(brief,count,model,seed,feedback="",endpoint="http://127.0.0.1:11434"):
    prompt=f"""你是中文动画编剧。根据用户梗概写完整短剧。只输出符合给定结构的JSON。
标题中文。theme现代选urban、明代选ming、废土选apocalypse。A和B填两位主角姓名，不加说明。每场角色仅此二人。全剧恰好{count}个场景。地点只填简短中文地名，选择最切题的场地，按故事顺序转换。
现代可用办公室、走廊、咖啡馆、教室、便利店、海边公路、雪后街道、公寓。明代可用雨巷、城门、码头。废土可用哨站、荒漠公路、废墟街道。
每场3至4个节拍，必须有两人的口语对白，以及一个推动剧情的可见动作。所有line都是角色本人说的直接引语，动作和说话同时发生，禁止前缀、括号、引号和旁白。第一场留下疑问，中间只给线索，最后一场才揭示谜底。台词简短自然，人物说话互相回应。不要让人物提前知道结局，不得把主角和配角的经历搞反。approach靠近，leave_side退开，look观察，turn转身，use操作。不要让两人离场。每句8到23个汉字。第一句必须引爆矛盾，最后一句必须兑现梗概结局。严禁重复句子，不加无关设定。每场只完成梗概里这场的一件事。最后一场的反转不得提前出现。严禁自己喊自己名字。
严格忠于下文。禁止擅自添加死亡、病情、身世、亲属、灾难、具体时间等梗概未提及的事实。先核对人物的目的和地点。优先使用梗概原话改写为第一人称对话。避免空洞格言。时间方向、因果关系与原文逐一对应。
梗概：{brief}
{feedback}"""
    if endpoint in ("modelhub","siliconflow","gemini"):
        prompt+="\n最后一场必须明确说出梗概里“原来”之后的完整真相，保留结局关键词，严禁改成悬念。若梗概给出收尾台词，逐字照写。"
        from cloud_screenplay import request_script
        return request_script(endpoint,model,prompt,schema(count))
    data=dict(model=model,prompt=prompt,format=schema(count),stream=False,think=False,keep_alive="3m",
              options=dict(num_ctx=6144,num_predict=count*750+400,seed=seed,temperature=.45))
    req=urllib.request.Request(endpoint+"/api/generate",json.dumps(data,ensure_ascii=False).encode(),{"Content-Type":"application/json"})
    with urllib.request.urlopen(req,timeout=240) as response:
        result=json.load(response)
    return json.loads(result["response"])




def review(doc,brief,model,seed,endpoint):
    """Ask for sparse line edits only, keeping all staging and cast intact."""
    beats=[b for scene in doc["scenes"] for b in scene["beats"]]
    script="\n".join(f"{i} {doc[b['actor']]}：{b['line']}" for i,b in enumerate(beats))
    prompt=f"""你是剧本逻辑校对员。只修正明显问题，最多改四句。找出台词里违反物理常识、和前文事实矛盾、人物叫自己名字、莫名其妙的空话。用自然、具体的短口语替换。严格保持说话者身份、原剧情和悬念揭晓顺序。每处只给行号i和该行改后的台词line，禁止输出姓名前缀、说明或未修改的句子。若没有问题输出空数组。
原始梗概：{brief}
剧本：
{script}"""
    fmt=obj(edits=array(obj(i=dict(type="integer",minimum=0,maximum=len(beats)-1),line=dict(type="string",minLength=2,maxLength=32)),0,4))
    payload=dict(model=model,prompt=prompt,format=fmt,think=False,stream=False,options=dict(temperature=.1,seed=seed,num_ctx=6144,num_predict=520))
    req=urllib.request.Request(endpoint+"/api/generate",json.dumps(payload,ensure_ascii=False).encode(),{"Content-Type":"application/json"})
    with urllib.request.urlopen(req,timeout=180) as response:
        changes=json.loads(json.load(response)["response"])["edits"]
    for edit in changes:
        b=beats[edit["i"]]
        if "：" not in edit["line"] and edit["line"].strip():
            b["line"]=edit["line"].strip()
    return changes

def ground_scenes(doc,brief,model,seed,endpoint,feedback=''):
    """Use explicit scene descriptions as the source of dialogue when available."""
    import re
    parts=re.split(r"第[一二三四五六123456]场[：:， ]?",brief)
    if len(parts)!=len(doc["scenes"])+1:
        return False
    source=brief.replace(doc["A"],"甲").replace(doc["B"],"乙")
    prompt=f"""把下文改编为双人广播剧。A是甲，B是乙。只写对白。每场三句到四句。请逐句把梗概中的事件改为第一人称对话，按原来的顺序。角色说自己的事用我，说对方的事用你。禁用甲乙字样。每句不超过22字。不得增添原文没有的事实或数字。不要让两人说同一件事。每场最后一句要呈现这场的结果。不要重复台词。
{source}
{feedback}"""
    fmt=obj(scenes=array(obj(lines=array(obj(actor=choices("A","B"),line=dict(type="string")),3,4)),len(parts)-1,len(parts)-1))
    data=dict(model=model,prompt=prompt,format=fmt,stream=False,think=False,
              options=dict(num_ctx=6144,num_predict=500*len(parts),seed=seed,temperature=.35))
    req=urllib.request.Request(endpoint+"/api/generate",json.dumps(data,ensure_ascii=False).encode(),{"Content-Type":"application/json"})
    with urllib.request.urlopen(req,timeout=180) as response:
        scenes=json.loads(json.load(response)["response"])["scenes"]
    for scene,new in zip(doc["scenes"],scenes,strict=True):
        old=scene["beats"]
        scene["beats"]=[dict(b,action=old[j]["action"] if j<len(old) and old[j]["actor"]==b["actor"] else "say") for j,b in enumerate(new["lines"])]
    return True
