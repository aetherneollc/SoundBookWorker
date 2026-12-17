"""Map a premise to permitted local actions, never execute model code."""
import os,re,socket,urllib.error,urllib.request,json
from episode import CASTS,catalog,compile_job

def write(data):
    style=data['style']
    roles=CASTS[style]
    idea=data['idea'].strip()
    if not 1<=len(idea)<=8000:raise ValueError('故事梗概限1到8000字')
    key=os.getenv('GEMINI_API_KEY')
    model=os.getenv('GEMINI_MODEL','')
    if not key or not re.fullmatch('[a-zA-Z0-9._-]+',model):
        raise ValueError('请在本机设置 GEMINI_API_KEY 和 GEMINI_MODEL 后重启服务，或直接输入对白')
    settings=('废土西巷。林遥与沈砾送滤芯，守闸人开闸。只使用以下动作，每个动作最多一次，按故事删减。'
      'ruins街口 cargo沈砾拿箱 pair林遥接箱 sprint双人跑 load到车旁 wheel启动 tail红车追 reverse双车 dash驾驶 side侧拍 radio呼叫 gate摇闸 under过闸 trap拦住追车 stop到站 number门牌 relay跑向水泵 install装滤芯 water出水 finish二人对话 return送水 give交水。'
      if style=='west' else
      '海上机器人小七，阿梨在渔船上，巡检通过无线电对话。wide海面 face小七 back背影 radio呼叫 ship渔船 high闪光 rescue救援 dark关机 two船靠近。')
    if style=='stage':
        settings='库房与急救站。depot物资库，clinic急救站，talk说话，listen反应，bucket切换为一桶水，kit切换为医药箱，handoff交接当前道具。先建立场景，继承上镜的物品归属。'
    if style=='siege':
        settings=('西巷保卫战（空战+机甲对决+地面送滤芯）。旁白负责战况播报，林遥/沈砾/守闸人负责地面与无线电对话。只使用以下镜头名：'
          'cutaa全景俯瞰 cutab泵站 cutac巡防机群 cutbc引航机编队 cutcg俯冲轰炸 cutda执法机降落 cutdc桥上交锋 cutde冲锋对劈 '
          'cuteg断桥坠落 cutfb手摇闸 cutga备用电池重启 cutgc蓄力突刺 cutha铭牌特写 cuthe拔除接收器 cutii开闸放水 cutij全景收尾 '
          '以及地面镜头 ruins cargo pair sprint load wheel tail reverse dash side radio gate under trap stop number relay install water finish return give。')
    prompt=f"""根据梗概改编一集有起因和结局的中文短片。{settings}
固定角色 {roles}。仅输出 JSON 二维数组，每行严格为 [动作名,角色名,中文对白]，每句至多22字，静默动作后两项用空字符串。
不要使用未列出的动作，不要输出片尾。梗概如下
{idea}"""
    body={'contents':[{'parts':[{'text':prompt}]}],'generationConfig':{'responseMimeType':'application/json'}}
    req=urllib.request.Request('https://generativelanguage.googleapis.com/v1beta/models/'+model+':generateContent',
      data=json.dumps(body).encode(),headers={'x-goog-api-key':key,'Content-Type':'application/json'})
    try:
        with urllib.request.urlopen(req,timeout=150) as f:response=json.loads(f.read(500_000))
    except urllib.error.HTTPError as exc:
        if exc.code==429:raise ValueError('Gemini 请求触发限流（HTTP 429），草稿已保留，请稍后重试或直接手写对白') from None
        if exc.code in (401,403):raise ValueError('Gemini 密钥无效或无权限，草稿已保留，请轮换密钥或直接手写对白') from None
        if exc.code in (400,404):raise ValueError(f'Gemini 模型不可用或请求无效（HTTP {exc.code}），草稿已保留，请检查 GEMINI_MODEL 或直接手写对白') from None
        raise ValueError(f'Gemini 服务异常（HTTP {exc.code}），草稿已保留，请直接手写对白') from None
    except (TimeoutError,socket.timeout,urllib.error.URLError):
        raise ValueError('Gemini 连接超时或网络不可达，草稿已保留，可直接编辑对白离线制作') from None
    try:
        raw_text=response['candidates'][0]['content']['parts'][-1]['text']
        items=json.loads(raw_text)
    except (KeyError,IndexError,TypeError,json.JSONDecodeError):
        raise ValueError('Gemini 返回内容不是合法分镜 JSON，草稿已保留，请重试或直接手写对白') from None
    if not isinstance(items,list) or not 2<=len(items)<=120:raise ValueError('模型返回的分镜数量无效')
    lines=[]
    for entry in items:
        if not isinstance(entry,(list,tuple)) or len(entry)!=3 or not all(isinstance(x,str) for x in entry):
            raise ValueError('模型输出结构不合法，草稿已保留，请重新编排')
        action,actor,line=entry
        if action not in catalog(style) or actor not in roles+[''] or len(line)>22 or '\n' in line or bool(line)!=bool(actor):
            raise ValueError('模型输出超出场景能力，请重新编排')
        lines.append(f'[{action}]'+(actor+'：'+line if actor else ''))
    text='\n'.join(lines)
    compile_job(dict(title=data['title'],style=style,text=text))
    return {'text':text}
