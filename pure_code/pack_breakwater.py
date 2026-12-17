"""Package the browser edition with local media. Does not open a renderer or network."""
from pathlib import Path
import json,zipfile
from siege_plan import ROWS,CUTS,KINDS,cues
base=Path(__file__).resolve().parent
out=base/'output'/'Breakwater'
def timeline():
    motion=json.loads((base/'motion.json').read_text(encoding='utf-8-sig'))
    t=0
    shots=[]
    for duration,name,*_ in ROWS:
        s=dict(start=t,dur=duration)
        if name in CUTS:
            z,i,m,line,title=CUTS[name]
            s.update(zone=z,index=i,mode=m,line=line,title=title,duel=m in KINDS,hits=cues(m,duration,z*10+i))
        else:
            start,length=motion[name]
            s.update(west=start,rate=length/duration)
        shots.append(s)
        t+=duration
    assert t==600
    return shots
if __name__=='__main__':
    html=(base/'breakwater.html').read_text(encoding='utf-8-sig')
    html=html.replace('/*TIMELINE*/[]',json.dumps(timeline(),ensure_ascii=False))
    (out/'Breakwater.html').write_text(html,encoding='utf8')
    with zipfile.ZipFile(out/'Breakwater-10min.zip','w') as z:
        for file in (out/'Breakwater.html',out/'Breakwater.m4a',out/'Breakwater-Opening.mp4',base/'output'/'WestAlley-V3.mp4'):
            z.write(file,file.name)
    print((out/'Breakwater-10min.zip').stat().st_size)
