import random
from cast3d import *
from director import ROOMS,PEOPLE
from signage import sign
from main import ease
import faces

def room(key):
    data=ROOMS[key]
    hue=data['color']
    rng=random.Random(data['seed'])
    box(0,-.09,0,16,.18,16,data['floor'])
    box(0,2,-2.1,15,4,.2,'b29c7b')
    box(0,.79,-1.99,14,1.58,.09,hue)
    for i in range(-6,7):
        box(i,.002,0,.014,.004,12,ink)
        box(0,.002,i,12,.004,.014,ink)
    for s in [-1,1]:
        x=s*2.71
        box(x,1.48,-1.71,2.26,2.96,.27,ink)
        for k in range(5):
            box(x,.09+k*.58,-1.32,2.26,.067,.67,steel)
            for j in range(4):
                w=rng.uniform(.29,.45)
                h=rng.uniform(.19,.475)
                a=x-.789+.516*j
                box(a,.126+h/2+k*.58,-1.29,w,h,.37,rng.choice([hue,'b99155','ac6540','e1cda1']))
                box(a,.126+h/2+k*.58,-1.10,w*.55,.082,.02,chalk)
        rod((s*1.35,0,-1.89),(s*1.35,4,-1.89),.091,steel)
        box(s*1.21,3.25,-1.57,2.14,.078,.173,chalk)
        box(s*1.21,3.36,-1.57,2.37,.147,.276,ink)
        box(s*4,2,0,.18,4,8,hue)
        box(s*3.88,1.94,0,.084,1.46,2.42,'ffa85c')
        for j in range(-2,3):box(s*3.81,1.94,j*.49,.076,1.48,.061,ink)
    box(0,1.28,-1.89,2.33,2.56,.15,'49535a')
    for j in range(14):box(0,j*.127,-1.796,2.28,.02,.04,ink)
    sign(0,2.08,-1.8,2.21,.61,data['label'],'',hue)
    if key=='clinic':
        box(0,1.22,-1.7,.51,.139,.1,fire)
        box(0,1.22,-1.7,.139,.51,.1,fire)

def shoot(t,row,event,k):
    shot,name=row[1:3]
    state=event['after']
    faces.animate(k*row[0],name,t)
    t=k*row[0]
    side=-1 if name==state['left'] else 1
    if shot=='listen':side=-side
    if shot in ('talk','listen'):
        camera((-.266*side,1.59,1.31-.191*k),(.459*side,1.41,0),36)
    elif shot=='handoff':
        camera((.38-.76*k,1.35,2.23-k*.437),(0,1.19,0),38)
    else:camera((1.77-1.4*k,1.91,3.52+.45*k),(0,1.33,-.46),42)
    room(state['room'])
    donor=-1 if event['before']['owner']==state['left'] else 1
    amount=ease((k-.19)*1.65) if shot=='handoff' else 0
    x=.146*donor*(1-2*amount)
    bucket=state.get('prop')=='bucket'
    push(x,1.104,0)
    if bucket:water_bucket()
    else:crate()
    pop()
    for s in (-1,1):
        actor=state['left' if s<0 else 'right']
        person=PEOPLE[actor]
        small=person['type']=='female'
        h=.93 if small else 1
        dist=.515-x*s
        grip=None
        if shot=='handoff' or s==donor:
            pull=(ease((k-.76)*4) if s==donor else 1-ease(k*4)) if shot=='handoff' else 0
            grip=((.181 if bucket else .144)/h,1.11/h,(dist-(.134 if bucket else .132)-.228*pull)/h)
        push(s*.515,0,0,s*90)
        human(t,small,keeper=person['type']=='keeper',look=32*s if shot in ('talk','listen') else 15*s,reach=grip,profile=(actor,person))
        pop()
    return finish()
