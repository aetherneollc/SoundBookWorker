"""Layered river basin, hydraulic works and aircraft. All geometry in world space."""
from raster import *
from random import Random
from main import ease
ink='172437'; gun='374a60'; sand='c7ac8d'; shell='e7dfc6'; brass='ec9d36'; red='b33626'; ice='68faff'; hot='ff5928'
def unlit():o.glDisable(2896)
def lit():o.glEnable(2896)
def warmup():
    for r in (.3,.5,.8,1,1.25):
        for n in (6,8,12,14,24,32):tube(r,n)
warmup()
def static(func):
    @lru_cache(None)
    def compile_mesh(args):
        i=list_start()
        func(*args)
        o.glEndList()
        return i
    return lambda *args:o.glCallList(compile_mesh(args))
def beam(a,b,r,m):rod(a,b,r,m,sides=6)
def ring(x,y,z,r,w,mat,n=40):
    for j in range(n):
        a=j*2*pi/n;b=(j+1)*2*pi/n
        beam((x+r*cos(a),y+r*sin(a),z),(x+r*cos(b),y+r*sin(b),z),w,mat)

@static
def skyline(zone):
    rng=Random(912+zone)
    for side in (-1,1):
        for i in range(64):
            x=side*rng.uniform(12,69)
            z=rng.uniform(-77,39)
            w=rng.uniform(1.2,4.1)
            h=rng.uniform(4,14)+.37*(abs(x)-12)
            mat=rng.choice([gun,'526377','556278','80685f','736360'])
            box(x,h/2-8,z,w,h,w*.86,mat)
            box(x,h-7.8,z,w*.74,.54,w*.6,ink)
            if i%3==0:
                beam((x,h-8,z),(x,h-4,z),.037,ink)
                box(x,h-4,z,.11,.12,.11,hot)
            for j in range(int(h/1.25)):
                y=h-8.65-j*1.25
                box(x,y,z,w+.04,.38,w*.86+.04,ink)
                if (j+i)%4==0:
                    unlit()
                    box(x-side*w*.505,y,z,.05,.115,w*.55,'ffc781')
                    box(x,y,z+w*.435,w*.7,.09,.04,'ffc781')
                    lit()
            for s in (-1,1):
                box(x+s*w*.43,h/2-8,z+w*.44,.15,h,.19,sand)
        for z in range(-72,51,9):
            x=side*10
            box(x,-5,z,2,9,8.99,gun)
            for y in (-2,-.84):
                beam((x-side,y,z-4.5),(x-side,y,z+4.5),.22,brass)
            box(x,-3,z,3,8,.52,ink)
            beam((x,0,z),(x,2.8,z),.064,gun)
            box(x,2.75,z,.33,.15,.33,hot)
    for z in (-49,-25,22,49):
        box(0,3,z,49,.46,1.8,ink)
        box(0,3.18,z,49,.12,1.87,sand)
        for s in (-1,1):
            box(7*s,.55,z,.65,16,1,gun)
            for j in range(1,6):
                for d in (-1,1):
                    beam((s*7,8.6-.33*j,z),(s*7+j*d*1.27,3.23,z),.042,ink)
    box(0,-8.1,0,155,.18,160,'614f49')
    for i in range(200):
        x=rng.uniform(-10,10);z=rng.uniform(-58,36)
        ball(x,-7.98,z,rng.random(),rng.random()*.42,rng.random()*2,gun)
    for j in range(28):
        x=rng.uniform(-62,62);z=rng.uniform(-76,-57)
        box(x,0,z,5,rng.uniform(22,56),6,gun)

@static
def dam():
    for x in range(-24,25,6):
        box(x,1,-16,5.94,18,3.4,'7b736b')
        box(x,.1,-14.1,4.9,14,.6,ink)
        for j in range(13):box(x,j-6,-13.73,4.74,.89,.45,gun)
        for s in (-1,1):
            box(x+s*2.71,1,-13.74,.44,18,2.1,sand)
            box(x+s*2.71,7.3,-12.63,.34,3,.18,red)
        box(x,10,-16,5.9,.42,4.7,ink)
        box(x,10.4,-14,.84,.52,1,brass)
    for s in (-1,1):
        x=9*s
        box(x,12,-16,3.6,5,4,gun)
        box(x,14,-16,4.6,1.4,5,ink)
        unlit();box(x,14,-13.46,4.38,.43,.12,'ffc76c');lit()
        for j in range(4):beam((x-1+j*.6,14,-16),(x-1+j*.6,16+j*.93,-16),.055,ink)
    ring(0,7,-12.42,3.8,.39,ink)
    ring(0,7,-12.15,3.56,.124,brass)
    for j in range(12):
        a=j*pi/6
        beam((0,7,-12.4),(3.6*cos(a),7+3.6*sin(a),-12.4),.11,gun)

@static
def deck(zone):
    rng=Random(112+zone)
    box(0,-.53,0,35,1,12,gun)
    for i in range(-9,10):
        for j in range(-3,3):
            box(i*1.9,-.055,1.9*j+.95,1.885,.1,1.884,rng.choice(['5f6065','686b73','67656a']))
        for s in (-1,1):
            box(i*1.9,.003,s*4.8,1.83,.013,.08,brass)
            box(i*1.9,.12,s*5.56,1.81,.29,.61,ink)
            box(i*1.9,.26,s*5.56,.9,.06,.52,brass)
            if i%2:box(i*1.9,.007,s*2.93,1.3,.021,.073,shell)
    for s in (-1,1):
        for j in range(6):
            box(s*(4+j*.3),.01,0,.11,.025,1.36,sand)
    for j in range(78):
        x=rng.uniform(-10,10);z=rng.uniform(-4.5,4.5)
        if abs(x)<2 and abs(z)<1:continue
        box(x,.02,z,rng.random()*.24,.07,rng.random()*.21,gun)

def world(zone,ground=False,water=False):
    skyline(zone%3)
    if ground:deck(zone%2)
    if zone in (0,3,4,5,6,7,8):dam()
    if water:box(0,-4.1,0,18,.1,120,'398595')

def lens(eye,target,fov,zone):
    night=zone in (4,5,6,7)
    fog=(.32,.39,.53) if night else (.99,.67,.45)
    o.glFogfv(2918,vec(*fog,1))
    o.glFogf(2916,F(88))
    o.glLightModelfv(2899,vec(.47,.52,.68,1))
    camera(eye,target,fov)
    unlit();o.glDisable(2912)
    if night:
        push(*eye)
        o.glBegin(7)
        for j in range(48):
            for a,y,m in [(j,-50,'f27c50'),(j+1,-50,'f27c50'),(j+1,55,'111a34'),(j,55,'111a34')]:
                color(m);vertex(78*cos(a*pi/24),y,78*sin(a*pi/24))
        o.glEnd();pop()
    ball(eye[0]-12,eye[1]+(19 if night else 11),eye[2]-74,10,10,10,'ffffdc' if not night else 'ff9a62')
    o.glEnable(2912);lit()
def reset():
    o.glFogfv(2918,vec(.98,.68,.47,1));o.glFogf(2916,F(76))
    o.glLightModelfv(2899,vec(.42,.47,.59,1))

@static
def fighter(enemy):
    hull=red if enemy else shell
    lamp=hot if enemy else ice
    rod((0,0,.69),(0,0,-.83),.19,gun,.095,8)
    rod((0,0,-.83),(0,0,-1.37),.095,hull,.0285,8)
    ball(0,.138,-.27,.28,.224,.89,'162b40')
    for s in (-1,1):
        push(.56*s,.007,.18,-s*31)
        box(0,0,0,1.15,.067,.47,hull)
        box(.32*s,.04,0,.084,.025,.472,ink)
        box(.49*s,.03,0,.081,.054,.45,brass)
        pop()
        push(s*.26,0,.19)
        rod((0,0,-.52),(0,0,.66),.116,hull,sides=8)
        rod((0,0,.52),(0,0,.82),.127,ink,sides=8)
        push(0,.16,.453,25,X);box(0,0,0,.044,.47,.24,hull);pop()
        unlit()
        rod((0,0,.81),(0,0,1.14),.091,lamp,.0273,8)
        box(0,.11,-.21,.046,.023,.33,lamp)
        lit();pop()
def jet(x,y,z,enemy=False,bank=0,yaw=0,size=1,pitch=0):
    push(x,y,z,yaw)
    rotate(pitch,*X);rotate(bank,*Z);scale(size,size,size)
    fighter(enemy)
    lamp=hot if enemy else ice
    unlit();blend(True)
    for s in (-1,1):
        rod_a((s*.26,0,1.08),(s*.26,0,1.92),.098,lamp,.42,.015,8)
        rod_a((s*.26,0,1.08),(s*.26,0,1.52),.052,'ffffe6',.68,.012,8)
    end_blend();lit()
    pop()

@static
def carrier():
    for s in (-1,1):
        for j in range(3):
            x=s*(1.52+j*.93)
            box(x,0,.7*j,.87,1.37-j*.22,13-2*j,gun)
            box(x,.67-.11*j,.7*j,.8,.15,12.6-2*j,'9b8571')
            box(x,0,-6.5+1.7*j,.83,.76,.39,red)
            for k in range(11-j*2):
                box(x+s*.45,-.14,-5+1.82*j+k,.09,.27,.69,ink)
                unlit();box(x+s*.51,-.14,-5+1.82*j+k,.05,.092,.46,hot);lit()
            unlit();box(x,0,6.53-.3*j,.68,.49,.2,hot);lit()
    box(0,0,0,2.23,2.42,12,ink)
    box(0,1.2,1,1.48,2.25,3,gun)
    box(0,2.14,1,2.32,.46,2.4,ink)
    unlit();box(0,2.2,-.23,2,.16,.12,hot);lit()
    for i in range(7):beam((-.65+i*.2,2.2,1),(-.65+i*.2,2.67+i%3*.44,1),.033,ink)
def blast(at,age,size=1,seed=0):
    if not 0<=age<1.3:return
    rng=Random(seed)
    push(*at);scale(size,size,size)
    unlit();blend(True)
    if age<.42:
        fade=max(0.0,1.0-age/.42)
        r=.16+2.05*age
        ball_a(0,0,0,r*1.5,r*1.5,r*1.5,'ffffea',.9*fade)
        ball_a(0,0,0,r*2.4,r*2.4,r*2.4,'ff9e2c',.62*fade)
        ball_a(0,0,0,r*3.2,r*3.2,r*3.2,'ff4d1a',.36*fade)
        ball_a(0,0,0,r*5.1,.065,r*5.1,'ffd980',.54*fade)
    sparks=[]
    for j in range(18):
        a=rng.random()*tau;v=rng.uniform(.9,6.4)
        vx=v*cos(a);vy=rng.uniform(.5,6.1);vz=v*sin(a)
        loc=(vx*age,vy*age-4.9*age**2,vz*age)
        sparks.append((loc,vy))
        if age<.78:
            sf=max(0.0,1.0-age/.78)
            rod_a(loc,(loc[0]-.075*vx,loc[1]-.075*(vy-9.8*age),loc[2]-.075*vz),.021,'ffcb42' if j%3 else 'fffacf',.85*sf,sides=6)
    end_blend()
    lit();blend(False)
    smoke_alpha=.52*max(0.0,1.0-age/1.3)**1.5
    for j in range(7):
        loc,vy=sparks[j]
        r=(1.32-age)*(.18+age*.94)
        tint='7c594e' if j<3 and age<.45 else '4a474f'
        ball_a(loc[0]*.36,age*(.95+vy*.28),loc[2]*.36,r,r,r,tint,smoke_alpha)
    end_blend()
    pop()
