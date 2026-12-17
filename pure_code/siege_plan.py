"""Ten-minute edit. All inserts have their own clock, camera and repeatable event cues."""
import json
from pathlib import Path
WEST=json.loads(Path(__file__).with_name('west.json').read_text(encoding='utf-8-sig'))
# Each entry lists an original cut, not a loop. The caption is a field report.
BOOK=[
('零水位',0,[
'vista|西巷断水，第七天。',
'well|城里最后一座泵站，停在了凌晨四点。',
'column|上游的巡防机群却在向城区集结。',
'eye|它们接到的最后一条指令，来自十二年前。',
'fort|封锁河道。拦截一切越界的车辆。',
'fleet','scan|哪怕车上装的只是一枚滤芯。',
'road','spire|旧桥边，还有一台守桥机没有收到指令。',
'wake|它的接收器，早就坏了。']),
('一条小路',3,[
'roof|横穿旧城，最快也要十分钟。',
'launch','wing|空中有三架旧式引航机。',
'escort|它们原本只负责给夜航的船照路。',
'convoy','swarm|红灯亮起。第一道封锁线合拢了。',
'chase','burst','veer|一号引航机脱队，故意压低了高度。',
'pass|它要让所有探头都看见自己。']),
('诱饵',6,[
'run|河床上空，距桥头还有两公里。',
'hunt','volley','bank','fire|一号机的左翼中弹了。',
'fall','dive|它把最后一点推力留给了这次俯冲。',
'strike','wreck|探照灯熄灭了。',
'road|车队穿过缺口。两架引航机继续向西。']),
('桥上的人',8,[
'gatehouse|高架桥的另一头，执法机已经落地。',
'drop','march','guard|守桥机第一次离开了自己的哨位。',
'rush','cross','counter','block','kick','recoil|第一道防线被撞开了。']),
('断桥',10,[
'over|桥面下，是西巷唯一的输水管。',
'slash','duck','combo','lock|守桥机不能再后退了。',
'break','sweep','slam','crack|桥面断了。下面的水管还在。',
'drift|两台重机一同坠入了干河床。']),
('手摇闸',12,[
'fort|闸门卡死在最低处。',
'well|摇柄每转一圈，闸门只升高两厘米。',
'fleet','escort|最后两架引航机分头飞向闸顶。',
'burst','dive','volley','strike|二号机撞毁了东侧炮位。',
'wing|三号机已经没有弹药。',
'pass|它开始在西侧炮口前来回穿行。']),
('再站一次',14,[
'wreck|河床里，守桥机的备用电池接通了。',
'wake','rise','eye|对面的执法机还在锁定那辆车。',
'charge','block','cross','thrust','kneel|执法机失去了平衡。',
'lock|守桥机扣住了它的右臂。']),
('最后一道命令',16,[
'core|执法机的胸口，有一块和它相同的铭牌。',
'pairing|两台机器曾经守着同一座桥。',
'counter','rip','pulse|守桥机拔掉了对方的接收器。',
'silence','eye|十二年来，第一次没有命令传来。',
'stand|那台红色的机器站了起来。',
'over|闸门正在回落。两台机器都看向了桥下。',
'column|还有一批巡防机，正赶往泵站。']),
('开河',18,[
'swarm|距离水泵重新启动，还有五十七秒。',
'salvo','shield|这一次，红色的机器挡在前面。',
'storm','beacon|三号机带着两台守桥机的识别信号飞过闸口。',
'sector|巡防系统在两岸都认出了自己人。',
'cease|炮口抬高了。',
'wing|三号引航机，返航。',
'river|上游开闸。水流开始冲洗沉积了七天的管道。',
'vista|西巷十七号，听见了吗？'])]
LENGTHS=(7,6,5,4,6,5,5,6,6,7)
KINDS='guard rush cross counter block kick recoil slash duck combo lock break sweep slam crack drift rise charge thrust kneel core pairing rip pulse silence stand shield storm wake eye march drop'.split()
CUTS={}
def edit():
    rows=[]
    pos=0
    for chapter,(title,stop,items) in enumerate(BOOK):
        rows.extend(WEST[pos:stop])
        pos=stop
        for idx,(item,duration) in enumerate(zip(items,LENGTHS,strict=True)):
            mode,_,line=item.partition('|')
            tag='cut'+chr(97+chapter)+chr(97+idx)
            CUTS[tag]=(chapter,idx,mode,line,title)
            rows.append([duration,tag,'','',0,0,0,0,0,'score'])
    return rows+WEST[pos:]
ROWS=edit()
# Reserve natural pauses for the local MOSS takes without extending the master.
for row in ROWS:
    row[0]+={'cargo':1,'sprint':1,'dash':2,'cutaa':-1,'cutba':-1,'cutca':-1,'cutda':-1}.get(row[1],0)
assert sum(r[0] for r in ROWS)==600

def ramp(v):
    v=min(1,max(0,v))
    return v*v*(3-2*v)

def contact(dt,attacking,window):
    # Defensive guard rises first. Both weapons meet only at impact.
    phase=dt/window
    if attacking:return ramp((phase+.57)/.55)*(1-ramp((phase-.05)/.48))
    return ramp((phase+.91)/.88)*(1-ramp((phase-.09)/.78))

LAND=.70

def recoil(age):
    # Delayed peak, then a small opposing recovery.
    if age<=0:return 0.
    from math import exp,sin
    return 1.47*exp(-4.9*age)*sin(17*age)

def bounce(age):
    if age<0:return 0.
    return sum(4*h*u*(1-u) for a,b,h in [(0,.36,.158),(.36,.54,.036)]
               if 0<(u:=(age-a)/(b-a))<1)

def collapse(mode,k):
    if mode=='crack':return ramp((k-.78)/.22)*.23,.59*ramp((k-.78)/.22)
    if mode=='drift':return .23+.77*ramp(k*4.1),.59+7.41*min(1,k/LAND)**2
    return 0,0

def cues(mode,duration,seed):
    import random
    rng=random.Random(seed)
    beats={'rush':[.26,.41,.79],'cross':[.14,.39,.51,.84],
           'block':[.21,.32,.71],'counter':[.16,.54,.68,.81],
           'kick':[.32,.79],'crack':[.23,.78],'drop':[.21],
           'combo':[.11,.23,.33,.55,.67,.84]}
    if mode in beats:return [duration*x for x in beats[mode]]
    if mode in ('rush','cross','counter','block','kick','slash','duck','combo','break','sweep','slam','crack','charge','thrust','rip','storm','shield'):
        n={'combo':8,'kick':3,'slam':2,'crack':2,'rip':2,'thrust':3,'storm':9}.get(mode,5)
        return [duration*(.18+.69*(i+rng.uniform(-.18,.18))/max(n-1,1)) for i in range(n)]
    if mode in ('burst','volley','fire','strike','salvo','hunt','pulse','drop','fall'):
        return [duration*k for k in (.22,.37,.51,.74,.82)]
    return []


def shot_cache_state(rows, i):
    # Faces and speech in West shots use absolute episode time.
    tag = rows[i][1]
    if tag in CUTS:
        return ('siege', tag)
    from gait import segment
    route = segment(rows,i) if tag in ('sprint','load') else None
    return ('west', tag, sum(row[0] for row in rows[:i]), route)
