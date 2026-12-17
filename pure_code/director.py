"""Scene layout, blocking and prop continuity, with an audit trail per cut."""
import json
from pathlib import Path
SETS=json.loads(Path(__file__).with_name('sets.json').read_text(encoding='utf-8-sig'))
PEOPLE=SETS['cast']
ROOMS=SETS['rooms']
def templates():
    return [[4,key,'','',0,0,0,0,0,fx] for key,fx in
            [(k,'low') for k in ROOMS]+[('bucket','low'),('kit','low'),('talk','low'),('handoff','knock'),('listen','low'),('credits','warm')]]

def track(style,rows,initial=None):
    state={}
    if style=='stage':
        state=dict(room=next(iter(ROOMS)),left='沈砾',right='林遥',owner='沈砾')
        if initial:
            if set(initial)-{'prop'}!=set(state) or initial.get('prop','kit') not in ('kit','bucket') or initial['room'] not in ROOMS or any(initial[s] not in PEOPLE for s in ['left','right','owner']) or initial['left']==initial['right'] or initial['owner'] not in (initial['left'],initial['right']):
                raise ValueError('上集角色或地点不在当前资源库')
            state.update(initial)
    trace=[]
    for i,r in enumerate(rows):
        key,name=r[1:3]
        before=state.copy()
        if style=='stage':
            if key in ROOMS:state['room']=key
            if key in ('kit','bucket'):state['prop']=key
            if name and name not in [state['left'],state['right']]:
                replace='right' if state['owner']==state['left'] else 'left'
                state[replace]=name
            # Introduce the recipient on the establishing cut, before hands meet.
            if key in ('bucket','kit') and i+1<len(rows) and rows[i+1][1]=='handoff':
                receiver=rows[i+1][2]
                if receiver and receiver not in (state['left'],state['right']) and name in ('',state['owner']):
                    state['right' if state['owner']==state['left'] else 'left']=receiver
            if key=='handoff':
                state['owner']=state['right'] if state['owner']==state['left'] else state['left']
        elif style=='west':
            if key in ('cargo','pair','sprint','load','relay') and state.get('pump'):
                raise ValueError(f'镜头 {i+1} 滤芯已安装，不能再次搬运')
            if key in ('install','water','finish','give','return'):state['pump']=True
            if key=='gate':state['gate']='opening'
            if key=='trap':state['gate']='closed'
            if key=='under' and state.get('gate')=='closed':raise ValueError('闸门已关闭，请先加入 gate 镜头')
        else:
            if r[9]=='rope':state['rescued']=True
            elif key=='rescue' and state.get('rescued'):raise ValueError('船长已获救，请移除重复救援')
        trace.append(dict(before=before,after=state.copy()))
    return trace

def bind(rows,trace):
    from interiors import shoot
    def draw(t,i,k):
        return shoot(t,rows[i],trace[i],k)
    draw.local_clock=True
    draw.cache_state=lambda i:trace[i]
    return draw
