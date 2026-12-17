"""SoundBookWorker / West Alley."""
import json,argparse,gait
from main import HERE, render, ease
from city import *
from station import station,route
from end_scene import gift,valve

# Action-local animation spans are independent of dialogue, order and episode time.
def bind(rows):
 def draw(t,index,k):
  return frame(t,index,k,rows)
 draw.cache_state=lambda i: gait.segment(rows,i) if rows[i][1] in ("sprint","load") else None
 return draw

def frame(t,index,k,rows=None):
 rows=shots if rows is None else rows
 row=rows[index]
 shot=row[1]
 from faces import animate
 animate(t,row[2])
 start,span=motion[shot]
 t=start+span*k
 if shot=='pair' and k<.42:
  camera((-.213,1.534,1.08-.24*k),(.439,1.51,0),31)
  street(0)
  push(.467,0,0,90);human(t,True,look=31-19*ease((k-.22)*5));pop()
  return finish()
 if shot=='gate' and k<.63:
  a=6.283*k*2.04
  camera((1.84-.45*k,1.45+.46*k,1.81),(0,1.36,.669),42)
  street(296)
  push(-3.88,0,-1.26);gate(.33+2.1*ease(k));pop()
  valve(degrees(a))
  push(0,0,.997);human(t,keeper=True,crank=a,look=-18);pop()
  return finish()
 if shot in ('return','give','credits'):
  gift(t,k,shot)
  return finish()
 d=11*(t-19)
 gap=9+2*sin(t*.8)
 hero=0
 foe=2.54+0.66*sin(t*.79)
 if t>33:
  slip=ease((t-33)/4)
  gap+=(31-gap)*slip
  foe*=1-slip
 if shot in ('ruins','pair','cargo','sprint','load','relay','finish','install','water','number'):
  d=357.5 if shot in ('install','water','finish','number') else 0
  if shot=='ruins':
   camera((-2.21,3.07-1.4*k,7.3-2*k),(2.9,1.79,-2.16),52)
  elif shot=='number':
   camera((1.12-1.86*k,2.86-.74*k,4.15+2.97*k),(-.24,3.11-.78*k,0),38)
  elif shot=='cargo':camera((1.23-k,1.19,1.91),(0,1.206,0),37)
  elif shot=='pair':camera((-.36+k*.58,1.437,2.19),(0,1.33,0),36)
  elif shot=='sprint':camera((-4.63,1.14,2.43-5*k),(.1,.97,0),46)
  elif shot=='load':camera((4.22,1.04,2.7-k),(.2,1,-1.68),47)
  elif shot=='relay':camera((2.89,1.57,2.21+1.14*k),(-.04,1.18,-.95),47)
  elif shot=='install':camera((1.48+.21*k,1.28,1.98),(.03,1.09,.64),42)
  elif shot=='water':camera((2.49,1.26-.57*k,2.44),(1.22,.758,0),29)
  else:camera((1.98+1.6*k,1.43+2.22*k,4.53+4.9*k),(.03,1.39+k,0),43)
  if shot in ('sprint','load'):
   sec=t-12
   d=gait.path(rows,index,k)
   push(0,0,d-22.2);truck(t,0);pop()
   for s in [-1,1]:
    push(1.43*s,0,-.64 if s<0 else 0)
    human(sec,s>0,True,s>0,distance=d);pop()
  elif shot in ('install','water','finish','number'):
   station(t)
   pump(t,ease(k) if shot=='install' else int(shot!='number'),shot!='number')
   if shot=='finish':
    for s in [-1,1]:
     push(s*1.06-.33,0,1.14,180-47*s);human(t,s>0,look=-24*s);pop()
   elif shot=='install':
    slide=min(1,ease(k)*3)
    push(0,0,1.201-.128*slide)
    human(t,reach=(.237,.956,.359+.192*slide))
    pop()
  elif shot=='relay':
   d=gait.path(rows,index,k)
   push(0,0,d+3.5);truck(t,0);pop()
   push(0,0,d-13.3);station(t);pump(t,0,False);pop()
   human(t,False,True,True,distance=d)
  else:
   push(-2.2,0,-4.22);truck(t,0);pop()
   if shot=='cargo':
    push(0,0,0,180);human(t,False,False,True,look=19);pop()
   else:
    if shot=='pair':
     # One prop throughout the handoff.
     a=ease((k-.3)*2)
     x=-.114+.228*a
     push(x,1.12,0);crate();pop()
     push(-.467,0,0,-90)
     human(t,look=-12,reach=(.151,1.13,.467+x-.27*ease((k-.75)*4)))
     pop()
     push(.467,0,0,90)
     human(t,True,look=8,reach=(.153,1.13/.93,(.467-x-.18*(1-ease(k*4)))/.93))
     pop()
    else:
     for s in [-1,1]:
      push(.565*s,0,0,180-44*s);human(t,s>0,False,s<0,look=-24*s);pop()
  street(d+344.2 if shot=='relay' else d)
  return finish()

 # Vehicles and the road are evaluated relative to a moving camera origin.
 if shot=='wheel':
  d=16.5*k*k
  camera((-2.63,.46,-2.44+.85*k),(-1,.51,-1.28),46)
 elif shot=='tail':
  camera((4.36,1.06+.75*k,3.02), (foe,1.14,gap),34)
 elif shot=='reverse':
  camera((3.84-1.5*k,1.36,-8.58),(0,1.1,1.3),32)
 elif shot in ('dash','radio','gate'):
  rear_view(t,d-16.5,foe,gap)
  camera((-.42,1.441+.006*sin(31*t),.076),(-.42+(.85 if shot=='radio' else .17)*sin(k*pi),1.06,-2.81),74)
 elif shot=='side':camera((5.19,1.4,11.3-7*k),(0,1,4-7*k),54)
 elif shot=='under':camera((-2.08,1.08,-5.24),(0,1.03,0),47)
 
 elif shot=='stop':
  d=352+44*(k-.5*k*k)
  camera((-4.23,2.97+1.21*k,6.13),(1,1.33,-4.7),41)
 if shot!='wheel':
  d-=16.5

 if shot in ('gate','under','trap','radio'):
  foe=0
  gap=31
  gatez=(t-46.53)*11
  if shot=='trap':
   gap=gatez+3+max(0,1-k*1.55)**2*11.8
   camera((4.51,1.54,gatez+1.74),(0,1.21,gatez+3.2),54)
  push(0,0,gatez)
  gate(.31+2.13*ease((t-41)/4.5)-2.44*ease((t-46.94)/1.38))
  pop()
 street(d)
 if shot=='stop':
  push(0,0,-16.8-(1-k)**2*22)
  station(t);pump(t,0,False);pop()
 route(d)
 if shot=='dash':
  push(0,0,-33+44*k)
  box(3.98,.59,0,3.6,1.19,.66,ink)
  for j in range(6):
   push(2.5+j*.51,.64,.36,-25,Z);box(0,0,0,.24,.94,.05,gold);pop()
  box(3.58,1.53,0,2.26,.74,.33,ink)
  for j in range(3):
   for s in [-1,1]:
    push(2.84+j*.64,1.53+s*.136,.18,45*s,Z);box(0,0,0,.417,.11,.081,fire);pop()
  pop()
 if shot in ('dash','radio','gate'):cockpit(t,11)
 else:
  push(hero,0,0)
  truck(t,d)
  pop()
 if shot not in ('stop','wheel','dash','radio','gate'):
  push(foe,0,gap);truck(t,d-gap,True);pop()
 return finish()

shots=json.loads((HERE/'west.json').read_text(encoding='utf-8-sig'))
motion=json.loads((HERE/'motion.json').read_text(encoding='utf-8'))
if __name__=='__main__':
 p=argparse.ArgumentParser()
 p.add_argument('--preview',action='store_true')
 args=p.parse_args()
 render(shots,HERE/'output/WestAlley-V3.mp4','末日生存   /   送水的人',args.preview,
        scene=frame,location='旧纪元第 412 天    /    西巷')
