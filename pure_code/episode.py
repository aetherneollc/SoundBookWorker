"""Compile dialogue and named actions into an isolated, replayable episode."""
import json,math,re,sys,subprocess
from pathlib import Path
from main import HERE,render,validate
from local_voice import CAST,voice

def read(p):
    return json.loads(p.read_text(encoding='utf-8-sig'))

TEMPLATES={name:read(HERE/file) for name,file in [('west','west.json'),('sea','story.json')]}
CASTS={'west':['林遥','沈砾','守闸人'],'sea':['小七','阿梨','巡检','船长']}
RULES={
 'west':[('开闸|摇闸|手摇','gate'),('过闸|松手','under'),('拦住|落闸','trap'),('后面|追车|红车','tail'),('维修道|开车|安全带','dash'),('跑|快走','sprint'),('十七号|17号|门牌','number'),('装上|安装|插进','install'),('出水|水出来','water'),('接水|这桶|给您','give'),('滤芯|箱子','cargo')],
 'sea':[('落水|救生圈|抓紧','rescue'),('船|渔网','ship'),('闪|亮灯','high'),('关机|晚安','dark'),('信号|呼叫','radio')]}
import director
from siege_plan import ROWS as SIEGE
TEMPLATES["siege"]=SIEGE
CASTS["siege"]=CASTS["west"]+['旁白']
RULES["siege"]=[('断水|水位','cutaa'),('泵站','cutab'),('引航机|编队','cutbc'),('诱饵|俯冲','cutcg'),('执法机|守桥机|桥上','cutdc'),('断桥|坠入','cuteg'),('铭牌|接收器','cutha'),('开闸放水|冲洗|开河','cutii')]+RULES["west"]
TEMPLATES['stage']=director.templates()
CASTS['stage']=list(director.PEOPLE)
RULES['stage']=[('第一桶|这桶水|水桶','bucket'),('医药箱|急救箱','kit'),('急救|诊所|医务','clinic'),('仓库|物资库','depot'),('拿好|交给|给你|接着','handoff')]
def catalog(style):
    return {r[1]:r for r in TEMPLATES[style]}

def dialogue(style,text):
    bank=catalog(style)
    rows=[]
    for line in text.splitlines():
        if not line.strip():continue
        m=re.fullmatch(r'(?:\[([a-z]+)\]\s*)?([^:：]*?)(?:[:：](.*))?',line.strip())
        if not m:raise ValueError('格式错误 '+line[:25])
        action,name,words=m.groups()
        name=name.strip()
        words=(words or '').strip()
        if name not in CASTS[style] and (name or not action):raise ValueError('请按 角色：对白 输入，角色可用 '+ '、'.join(CASTS[style]))
        if bool(words)!=bool(name):raise ValueError('角色和对白须成对填写')
        if action and action not in bank:raise ValueError('未知镜头 '+action)
        for part,chunk in enumerate(re.findall(r'.{1,23}(?:[，。？！；、]|$)|.{1,24}',words) or ['']):
            fallback=('face' if name=='小七' else 'ship') if style=='sea' else ('pair' if name=='林遥' else 'gate' if name=='守闸人' else 'cargo')
            if style=='stage':fallback='talk'
            key=action or next((a for rule,a in RULES[style] if re.search(rule,chunk)),fallback)
            if part and style=='stage' and key=='handoff':key='talk'
            row=bank[key].copy()
            row[2:4]=[name,chunk]
            if style=='sea' and key=='rescue' and '抓紧' not in words:
                row=next(q.copy() for q in TEMPLATES[style] if q[1]=='rescue' and q[5])
                row[2:4]=[name,chunk]
            rows.append(row)
    if not rows:raise ValueError('缺少对白')
    end='credits' if style!='sea' else 'end'
    if rows[-1][1]!=end:rows.append(bank[end].copy())
    return rows

def compile_job(data):
    if not isinstance(data,dict) or not isinstance(data.get('title'),str) or not isinstance(data.get('style'),str):raise ValueError('需要片名和题材')
    style=data['style']
    title=data['title'].strip()
    if style not in TEMPLATES or not 1<=len(title)<=19:raise ValueError('题材或片名无效，片名限19字')
    if 'rows' in data:rows=data['rows']
    elif isinstance(data.get('text'),str):rows=dialogue(style,data['text'])
    else:raise ValueError('请填写对白或提交分镜数组')
    if not isinstance(rows,list) or not 1<=len(rows)<=240:raise ValueError('需要 1 到 240 镜')
    bank=catalog(style)
    for i,r in enumerate(rows):
        if not(isinstance(r,list) and len(r)==10 and type(r[0]) is int and 2<=r[0]<=20 and r[1] in bank
               and r[2] in CASTS[style]+[''] and isinstance(r[3],str) and len(r[3])<=26
               and bool(r[2])==bool(r[3]) and all(type(v) in (int,float) and 0<=v<=1 for v in r[4:9])
               and r[9] in {q[9] for q in TEMPLATES[style]}):
            raise ValueError(f'镜头 {i+1} 的角色、时长、动作或台词不合法')
    if style=='sea':validate(rows)
    if sum(r[0] for r in rows)>720:raise ValueError('单集最长720秒')
    initial=data.get('initial') if style=='stage' else None
    if initial is not None and not isinstance(initial,dict):raise ValueError('初始状态必须为对象')
    director.track(style,rows,initial)
    return dict(style=style,title=title,rows=rows,initial=initial)

def run(directory):
    job=compile_job(read(directory/'input.json'))
    rows=job['rows']
    print('合成对白',flush=True)
    for r in rows:
        if r[3]:
            seconds=len(voice(r[2],r[3],None))/44100
            r[0]=max(r[0],math.ceil(seconds+.5))
    compile_job(job)
    (directory/'plan.json').write_text(json.dumps(job,ensure_ascii=False,indent=2),encoding='utf8')
    trace=director.track(job['style'],rows,job.get('initial'))
    (directory/'continuity.json').write_text(json.dumps(trace,ensure_ascii=False,indent=2),encoding='utf8')
    kw={}
    if job['style']=='stage':
        kw=dict(scene=director.bind(rows,trace),location=director.ROOMS[trace[0]['after']['room']]['name'])
    if job['style']=='west':
        from west import bind
        kw=dict(scene=bind(rows),location='旧纪元第 412 天    /    西巷')
    if job['style']=='siege':
        from siege import bind
        kw=dict(scene=bind(rows),location='断 流    /    西巷保卫战')
    out=directory/'film.mp4'
    render(rows,out,job['title'],False,**kw)
    print('检查成片',flush=True)
    import imageio_ffmpeg
    result=subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(),'-v','error','-xerror','-i',str(out),
        '-map','0:v:0','-map','0:a:0','-progress','pipe:1','-f','null','-'],capture_output=True,check=True)
    frames=int(re.findall(rb'frame=(\d+)',result.stdout)[-1])
    if frames!=sum(r[0] for r in rows)*24:raise ValueError('成片帧数不符')
    from local_voice import usage
    report=out.with_suffix('.reuse.json')
    data=read(report)
    data['voices']=usage
    data['frames']=frames
    report.write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding='utf8')
    print('完成',frames,flush=True)

if __name__=='__main__':run(Path(sys.argv[1]).resolve())
