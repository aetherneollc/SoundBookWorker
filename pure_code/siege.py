"""Battle over the dry canal. The same cut definitions drive the camera, edit and score."""
from skyline import *
from siege_plan import CUTS,KINDS,cues
from sentinels import duel
from PIL import ImageFont,ImageDraw

@lru_cache(None)
def font(n):return ImageFont.truetype('C:/Windows/Fonts/msyhbd.ttc',n)

def air(mode,zone,index,t,dur):
    k=t/dur;seed=zone*10+index;v=1 if seed%2 else -1
    g=sin(k*pi)
    battle=mode in ('burst','volley','hunt','salvo','strike','fire','chase','bank','fall','dive','veer','run','pass')
    high=mode in ('vista','fleet','roof','column','swarm','sector','cease','over')
    altitude=14+3*sin(seed)
    flight=mode in ('launch','wing','escort','beacon') or battle
    hits=cues(mode,dur,seed)
    boom=min([t-x for x in hits if t>=x] or [100])
    shake=.19*exp(-boom*9)*sin(t*112)
    px=2.65*sin(t*1.24+seed)*(.94 if battle else .49)
    py=altitude+sin(t*2)*.36
    pz=17-34*k
    if mode in ('dive','fall','strike'):
        py=19.5-11*ease(k);pz=8-22*k
    if mode=='launch':py=6+11*ease(k)
    if mode=='pass':py=5+5*ease(k)
    if mode=='beacon':py+=7*k
    if high:
        eye=(v*(8-14*k),19+zone%3*2+4*cos(k*3.14+seed),26-k*16)
        aim=(0,8+3*g,-13);fov=54
        if mode=='over':eye=(3-6*k,18,6);aim=(0,0,-3)
        if mode=='column':eye=(-4+6*k,12+5*k,3);aim=(3,16,-10)
        if mode=='sector':eye=(7-14*k,24,5);aim=(0,1,-6)
    elif flight:
        a=seed%4
        if mode in ('dive','strike'):a=0
        if mode in ('fire','burst','salvo','hunt','volley') and k>.53:a=(a+2)%4
        eye=[(px*.65,py+1.29+g,pz+4.7),(px*.87+v*2,py-.57,pz-4.4),
             (px+v*(3.63+g),py+.48+sin(5*k),pz+2.15-4*k),(px*.36+v*2.1,py+3.66,pz+1.71)][a]
        aim=(px,py,pz+(-.78 if a==0 else .05));fov=56 if battle else 43
        if mode=='fall':eye=(px-4,py+3,pz+3)
    elif mode in ('fort','gatehouse','well','spire','scan','river'):
        eye=(v*(7-12*k),4+6*k,-2-3*k);aim=(0,7,-13);fov=57
        if mode=='well':eye=(3.7-7*k,8,-7.2);aim=(0,7,-12.4);fov=49
        if mode=='river':eye=(4-7*k,-2.5+5*k,2);aim=(0,-3,-13)
        if mode=='spire':eye=(3.3,1+4*k,1);aim=(9,10,-15)
    else:
        eye=(v*(4.7-7*k),1.1+2.5*k,6);aim=(0,1,-3);fov=52
        if mode=='wreck':eye=(v*4,2.1,3-4*k);aim=(0,.4,-2)
    lens((eye[0],eye[1]+shake,eye[2]),aim,fov,zone)
    world(zone,not flight and (not high or mode=='over') and mode!='river',mode=='river')
    if mode in ('road','convoy','over','wreck'):
        from city import truck
        if mode=='wreck' and zone==6:
            from sentinels import sentinel
            sentinel(-1,0,0,.45,.48,0,0,(0,0,0),0,k,mode,0,True)
        elif mode=='wreck':
            jet(.29,.32,-2,False,67,51,1.94)
            for j in range(5):blast((.33*j,.35,-2),(t+.31*j)%1.3,.45,j)
        else:
            push(-7+14*k,0,.42,-90);truck(t,t*7);pop()
    if mode in ('well','fort','scan','gatehouse','river'):
        if zone==5:
            for s in (-1,1):
                for j in range(5):
                    blast((s*4,10+j*.37,-12),(t+j*.26)%1.3,.87,j)
        push(0,7,-12.02,(-175*k if zone>4 else k*14),Z)
        for j in range(6):
            rotate(60,*Z);box(1.44,0,0,2.88,.21,.16,brass)
        pop()
        for s in (-1,1):
            src=(s*9,14,-13);dst=(s*5+6*sin(t*1.7),1,-4)
            unlit();beam(src,dst,.045,hot if zone!=8 else ice)
            blend(True);rod_a(src,dst,.26,hot if zone!=8 else ice,.22,.92,10);end_blend();lit()
    if mode=='river':
        for j in range(55):
            z=(j*7.92+t*7)%28-15
            box(7*sin(j*1.71),-4+.048*sin(j+t*4),z,.085,.052,1.28,'a4d9dd')
    if high or mode in ('fort','wing','escort','beacon','salvo','launch','gatehouse'):
        push(-3+5*k,17+sin(k*3),-22+8*k,18*v)
        scale(1.56,1.56,1.56);carrier();pop()
        for s in (-1,1):
            push(14*s,14+s*3,-29+7*k,12*s);carrier();pop()
    if high or mode in ('burst','volley','chase','hunt','salvo','launch'):
        for j in range(36 if high else 12):
            x=(j%6-2.5)*2.96+2.51*sin(t*.81+j//6)
            y=10+(j//6)*1.72+sin(j+t)
            z=-30+(32*k if zone<8 or mode=='swarm' else 32*(1-k))+j%6*.51-(j//6)*3
            jet(x,y,z,True,22*cos(t+j//6),180 if mode!='cease' else 180+180*ease(k),.55)
    if flight:
        if mode in ('wing','escort','launch') and zone<5:
            for s in (-1,1):jet(px+2.29*s,py+.35*s,pz+1.71,False,20*sin(t+s))
        if mode in ('hunt','chase','veer','run','bank','fire','pass'):
            for s in (-1,1):jet(px*.57+1.83*s,py+1.18,pz+5+cos(t),True,33*sin(t+s),0,.89)
        bank=34*sin(t*1.24+seed)
        if mode in ('bank','fall','veer'):bank+=360*ease(k)
        jet(px,py,pz,False,bank,0,1,-28*g if mode in ('strike','dive','fall') else 0)
        if mode in ('fall','fire'):
            for j in range(5):
                age=(t+j*.26)%1.3
                blast((px-.61,py+.57*age,pz+.36+3*age),age,.42,j)
        if mode=='beacon':
            unlit()
            for j in range(3):ring(px,py,pz+1,1+((t+j*.72)%2.16)*3,.027,ice)
            lit()
    if battle:
        for i in range(11):
            z=pz-12+((t*31+i*4.7)%22)
            x=px+1.68*sin(i*14.2+t*.92)
            y=py+1.34*cos(i*2.8+t)
            unlit();beam((x,y,z),(x+.093,y+.05,z+1.62),.021,hot if i%3 else 'ffe891');lit()
        for j,h in enumerate(hits):
            blast((px+1.22*cos(j*4),py+.65*sin(j*3),pz+.57+3*(t-h)),t-h,.61,j)
        if mode=='strike':blast((px,py,pz),t-dur*.77,3.12,seed)
    return finish()

def bind(rows):
    import west
    def draw(t,i,k):
        r=rows[i]
        cut=CUTS.get(r[1])
        if not cut:
            reset()
            return west.frame(t,i,k,rows)
        zone,index,mode,line,title=cut
        sec=k*r[0]
        im=(duel if mode in KINDS else air)(mode,zone,index,sec,r[0])
        d=ImageDraw.Draw(im,'RGBA')
        if not index and .15<sec<3.65:
            alpha=round(255*min(ease((sec-.15)*3),ease((3.65-sec)*2)))
            d.rectangle((66,422,70,513),(255,179,66,alpha))
            d.text((92,420),'CHAPTER   /   %02d'%(zone+1),font=font(19),fill=(255,203,105,alpha),stroke_width=1,stroke_fill=(13,18,32,alpha))
            d.text((89,447),title,font=font(48),fill=(255,252,236,alpha),stroke_width=2,stroke_fill=(13,18,32,alpha))
        if line and not r[3] and .43<sec<r[0]-.28:
            d.text((640,644),line,font=font(32),fill='white',stroke_width=3,stroke_fill='#0c1b2a',anchor='mm')
        return im
    draw.local_clock=True
    from siege_plan import shot_cache_state
    draw.cache_state=lambda i: shot_cache_state(rows, i)
    return draw
