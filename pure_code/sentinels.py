"""Two articulated industrial bridge guards. Feet, wrists and blade tips in world coordinates."""
from skyline import *
from siege_plan import cues
from gltf_mesh import draw_glb, ensure_bridge_crest
_CREST=ensure_bridge_crest()

def add(a,b):return tuple(x+y for x,y in zip(a,b))
def mul(a,k):return tuple(x*k for x in a)
def sub(a,b):return add(a,mul(b,-1))
def unit(a):return mul(a,1/max(.00001,hypot(*a)))
def joint(start,end,bend,length):
    v=sub(end,start);n=unit(v)
    d=sum(a*b for a,b in zip(n,bend))
    pole=unit(sub(bend,mul(n,d)))
    return add(mul(add(start,end),.5),mul(pole,sqrt(max(0,length**2-.25*hypot(*v)**2))))
def limb(a,b,w,paint):
    beam(a,b,w*.68,ink)
    rod(add(mul(a,.83),mul(b,.17)),add(mul(b,.83),mul(a,.17)),w,paint,w*.8,8)
    rod(add(mul(a,.34),mul(b,.66)),add(mul(b,.76),mul(a,.24)),w*.97,gun,sides=8)
def armor(pos,r,mat):
    ball(*pos,r*2,r*2,r*2,ink)
    rod(add(pos,(0,0,-r)),add(pos,(0,0,r)),r*.82,mat,sides=8)
    rod(add(pos,(0,0,r)),add(pos,(0,0,1.03*r)),r*.5,gun,sides=8)
@static
def chest(enemy):
    m=red if enemy else 'e4dfd1'
    led=hot if enemy else ice
    rod((0,-.39,0),(0,.012,0),.23,gun,.2875,8)
    for j in range(3):
        box(.07,-.29+j*.094,0,.44,.057,.43,ink)
    for s in (-1,1):
        push(0,0,.176*s,-12,Z)
        box(0,0,0,.54,.32,.33,m)
        box(.284,.06,0,.045,.119,.32,ink)
        unlit();box(.311,.058,0,.013,.034,.26,led);lit()
        box(-.31,.08,0,.19,.48,.265,gun)
        for i in range(4):box(-.417,.03+.06*i,0,.04,.031,.23,ink)
        pop()
    rod((.24,-.07,0),(.336,-.07,0),.139,ink,sides=8)
    unlit();rod((.336,-.07,0),(.35,-.07,0),.09,led,sides=8);lit()
@static
def helm(enemy):
    m=red if enemy else shell
    led=hot if enemy else ice
    box(0,0,0,.34,.29,.327,ink)
    ball(-.036,.064,0,.398,.34,.38,m)
    box(.107,-.061,0,.181,.18,.26,m)
    for s in (-1,1):
        box(.041,.019,s*.158,.295,.097,.082,gun)
        beam((-.05,.02,s*.194),(-.192,.328,s*.21),.019,brass)
        push(.139,.107,.114*s,-18,Z);box(0,0,0,.18,.081,.18,m);pop()
    box(.197,.011,0,.042,.109,.309,ink)
    unlit();box(.222,.014,0,.019,.045,.28,led);lit()
    for j in (-1,0,1):box(.205,-.099,.045*j,.015,.058,.018,gun)
def sentinel(s,x,y,lean,crouch,step,kick,target,contact,k,mode,active,dead,plant=None):
    f=-s;enemy=s==1
    paint=red if enemy else shell
    led=hot if enemy and not dead else ice
    base=(x,1.07-crouch+y,0)
    top=add(base,(f*lean,.48-.23*abs(lean),0))
    if mode not in ('drift','crack') and y<.14:shadow(x,0,1.6,.86)
    box(*base,.44,.29,.53,gun)
    for h in (-1,1):
        phase=step+h*pi*.5
        stride=sin(phase) if step else .48*h
        foot=((plant if plant is not None else x-.17*lean*f)+stride*.39,.115+y+(.198*max(0,cos(phase)) if step else 0),.19*h)
        if h==1:foot=add(foot,(f*kick*.82,1.13*kick,0))
        a=add(base,(0,-.025,.176*h))
        knee=joint(a,foot,(f,0,h*.17),.548)
        limb(a,knee,.131,gun);limb(knee,foot,.155,paint)
        armor(knee,.14,paint)
        box(*add(foot,(.079*f,0,0)),.437,.191,.239,ink)
        box(*add(foot,(.131*f,.057,0)),.296,.126,.244,paint)
        beam(add(base,(f*.14,-.08,.14*h)),add(knee,(-f*.06,.08,.11*h)),.031,brass)
        if mode not in ('drift','crack') and foot[1]<.23:shadow(foot[0],foot[2],.64,.37)
    push(*top,180 if enemy else 0)
    rotate(-lean*27,*Z);chest(enemy)
    draw_glb(_CREST,.295,-.07,0,s=.11,yaw=90,tint='f0b65a' if not enemy else 'd89242')
    push(.02,.39,0,(-43 if dead else 0)+sin(k*9)*6,Z);helm(enemy);pop();pop()
    for h in (-1,1):
        shoulder=add(top,(0,.057,.41*h))
        armor(shoulder,.208,paint)
        box(*add(shoulder,(-.034*f,.108,0)),.44,.147,.354,paint)
        box(*add(shoulder,(0,.12,.182*h)),.23,.058,.021,brass)
        for j in (-1,0,1):
            box(*add(shoulder,(j*.081,.12,.197*h)),.046,.035,.015,ink)
        unlit();box(*add(shoulder,(0,.166,.182*h)),.19,.018,.014,led);lit()
        if h==1:
            guard=add(shoulder,(f*(.32-.25*active),-.277+.15*sin(10*k),-.1))
            strike=add(target,(-f*.38,-.116,.12))
            hand=add(mul(guard,1-contact),mul(strike,contact))
        else:hand=add(shoulder,(f*(.354+.205*contact),-.24+.22*contact,.19))
        elbow=joint(shoulder,hand,(-.5*f,-1,h*.67),.426)
        limb(shoulder,elbow,.104,gun);limb(elbow,hand,.14,paint)
        armor(elbow,.112,gun);armor(hand,.11,ink)
        if h==1:
            a=.98+active*.98+.33*sin(k*8+s)
            idle=add(hand,(f*.91*cos(a),.91*sin(a),-.173))
            tip=add(mul(idle,1-contact),mul(target,contact))
            beam(hand,tip,.058,ink)
            unlit();beam(add(hand,(0,.027,.052)),add(tip,(0,0,.052)),.027,led)
            blend(True)
            rod_a(add(hand,(0,.027,.052)),add(tip,(0,0,.052)),.052,led,.32,sides=8)
            if contact>.12:
                prev_tip=add(tip,(0,.24*contact,-.18*f*contact))
                rod_a(hand,prev_tip,.036,led,.22*contact,.012,8)
            end_blend();lit()
            beam(add(hand,(0,.14,0)),add(hand,(0,-.14,0)),.038,brass)
from siege_plan import collapse,contact,LAND,bounce,recoil

@static
def spillway_detail():
    # Recessed service galleries and amber work lights behind the fighters.
    for x in range(-18,19,6):
        for h in (-5.6,-1.8,2.1,5.9):
            box(x,h,-13,5.94,.18,1.55,ink)
            for j in range(-3,4):
                box(x+j*.94,h+.43,-12.29,.052,.86,.052,brass)
            for y in (.42,.84):
                box(x,h+y,-12.29,5.97,.045,.045,brass)
            for side in (-1,1):
                a=x+2.22*side
                box(a,h-.18,-12.47,1.1,.24,.41,gun)
                unlit();box(a,h-.21,-12.25,.9,.106,.04,'ffd393');lit()
                beam((a,h,-12.36),(a,h-1.22,-13.53),.076,gun)
    rng=Random(442)
    for j in range(340):
        x,z=rng.uniform(-9,9),rng.uniform(-12,3)
        if abs(x)<3 and abs(z)<.7:continue
        r=rng.uniform(.03,.34)
        ball(x,-8.02,z,r*2,r*.62,r*1.2,rng.choice(('55433d','93725b','433d41')))
    for x in (-2.5,2.5):
        box(x,-6.08,-1.7,.25,3.94,.36,gun)
        box(x,-4.13,-1.7,.92,.14,.78,ink)
        for side in (-1,1):
            beam((x,-5.22,-1.7),(x+.85*side,-4.1,-1.7),.072,brass)
        unlit();box(x,-4.14,-1.29,.63,.061,.04,ice);lit()

@static
def leaf_detail(s,occupied):
    for j in range(6):
        z=j*1.92-4.8
        for x in (-.13,-2.87):
            for dz in (-.79,.79):
                rod((x*s,0,z+dz),(x*s,.012,z+dz),.041,ink,sides=6)
        box(-1.5*s,.003,z-.88,2.54,.006,.024,'96918a')
    for side in (-1,1):
        box(-1.5*s,.006,side*2.77,2.91,.012,.32,ink)
        for i in range(12):
            push(-s*(.21+i*.235),.015,side*2.77,32*s)
            box(0,0,0,.104,.008,.31,brass);pop()
        box(-1.5*s,.12,side*5.56,2.98,.24,.49,ink)
        for i in range(5):
            unlit();box(-s*(.31+i*.59),.21,side*5.3,.34,.058,.04,'ffbe63');lit()
    if occupied:shadow(-1.94*s,0,1.52,.84)

def bridge_split(opening):
    spillway_detail()
    # Each leaf pivots on a fixed abutment. The independent pipe stays intact.
    for s in (-1,1):
        box(10*s,-.52,0,14,1,11.8,gun)
        for span in range(4):
            push((6+3*span)*s,0,0)
            for j in range(6):
                box(-1.5*s,-.07,j*1.92-4.8,2.98,.14,1.89,gun if j%2 else '67656a')
            for z in (-4.8,4.8):box(-1.5*s,.012,z,2.94,.024,.09,brass)
            leaf_detail(s,False)
            pop()
        push(3*s,0,0,s*opening*84,Z)
        box(-1.5*s,-.4,0,2.99,.73,11.8,ink)
        for j in range(6):
            box(-1.5*s,-.07,j*1.92-4.8,2.98,.14,1.89,gun if j%2 else '67656a')
        for z in (-4.8,4.8):box(-1.5*s,.012,z,2.94,.024,.09,brass)
        leaf_detail(s,True)
        pop()
    rod((-11,-3.7,-1.7),(11,-3.7,-1.7),.33,'309fa8',sides=32)
    for side in (-1,1):
        rod((-10,-3.7+side*.19,-1.427),(10,-3.7+side*.19,-1.427),.022,shell,sides=8)
    for i in range(-6,7):
        for j in range(8):
            a=j*pi/4
            y,z=-3.7+.377*cos(a),-1.7+.377*sin(a)
            rod((i-.09,y,z),(i+.09,y,z),.037,ink,sides=6)
        rod((i-.07,-3.7,-1.7),(i+.07,-3.7,-1.7),.382,brass,sides=24)

def duel(mode,zone,index,t,dur):
    k=t/dur;seed=zone*10+index
    hits=cues(mode,dur,seed)
    n,at=min(enumerate(hits or [-99]),key=lambda p:abs(t-p[1]))
    dt=t-at;attack=(-1 if (n+seed)%2 else 1)
    window=min([.39]+[abs(h-at)*.49 for h in hits if h!=at])
    impact=exp(-max(dt,0)*12) if dt>=0 else 0
    strike=contact(dt,True,window)
    windup=exp(-((dt/window+.64)/.33)**2)
    lock=mode in ('lock','pairing','rip')
    if lock:strike=.88+.12*sin(t*7)**2
    if mode in ('storm','shield'):strike=.61
    target=(.04*sin(t*4),1.48+.25*sin(n*7.6+seed)+.09*sin(t*4),.265)
    if mode in ('kick','sweep','slam'):target=(0,1.14,.21)
    if mode in ('thrust','rip'):target=(.38,1.43,.15)
    focus=-1 if mode in ('wake','rise','guard') else 1
    close=mode in ('eye','wake','core','silence')
    running=mode in ('rush','charge','march')
    far=mode in ('drop','drift','crack','storm','stand')
    arc=(seed%5-2)*.185+(k-.5)*(1.02 if seed%2 else -1.1)
    dist=(4.67 if far else 3.17)+.56*cos(4*k+seed)
    if mode in ('kick','sweep','slam'):dist+=.55
    if close:
        arc=-focus*.78+.45*(k-.5)
        dist=1.29-.27*k
    elif lock:dist=2.27+.39*cos(k*4)
    elif mode in ('combo','slash','counter','cross','block') and .33<k<.69:
        arc=-.65 if mode=='block' else -.52
        dist=2.43
    tx=focus*.905 if close else .09*sin(t*2)
    ty=(1.48 if mode=='core' else 1.88) if close else (1.34 if dist<2.6 else 1.065)
    camy=ty+.13 if close else max(.26,1.25+1.15*sin(seed+k*3))
    if mode in ('sweep','over','drift'):camy=4.5-2.1*k
    if running and k<.32:dist+=2-6*k
    shake=impact*.096
    opening,offset=collapse(mode,k)
    age=t-LAND*dur
    if mode=='crack':dist=5.45;camy=2.4;arc=.23
    if mode=='drift':
        arc=.18;dist=6.4;camy=1.56
        camy+=.135*recoil(age)
        dist-=1.9*ease((k-.55)*3)
        ty-=.56*ease((k-.41)*3)
        if k>.88:
            camy=4.8;ty=4.27;dist=3.93;arc=-.31+.44*(k-.88)/.12
    lens((tx+dist*sin(arc),camy+shake*sin(70*t)-offset,dist*cos(arc)),(tx+shake*cos(87*t),ty-offset,0),40 if close else 48,zone)
    if mode in ('drift','crack'):
        world(zone,False)
        bridge_split(opening)
    else:world(zone,True)
    # Limit specular and strike lighting to the two rigs.
    o.glPushAttrib(0x40)
    o.glMaterialfv(1032,4610,vec(.34,.38,.46,1))
    o.glMaterialf(1032,5633,F(26))
    o.glEnable(16385)
    o.glLightfv(16385,4611,vec(.8,.55,.46,0))
    o.glLightfv(16385,4609,vec(.32,.43,.57,1))
    o.glLightfv(16385,4610,vec(.62,.83,1,1))
    if impact>.005:
        o.glEnable(16386)
        o.glLightfv(16386,4611,vec(*target,1))
        o.glLightfv(16386,4609,vec(2*impact,1.1*impact,.32*impact,1))
        o.glLightf(16386,4617,F(1.55))
    for s in (-1,1):
        moving=running or mode in ('recoil','stand')
        response=sum(recoil(t-at) for j,at in enumerate(hits) if (-1 if (j+seed)%2 else 1)!=s)
        retreat=response*.21 if mode not in ('crack','drop') else 0
        d=1.06-.211*strike+retreat
        if running:d+=1.56*(1-ease(k*5))
        if mode=='recoil':d+=.33*ease(k*3)
        if mode=='march':d+=.24*sin(t*3)
        y=0
        if mode=='drop' and s==1:y=4.7*(1-ease(k*4.7))
        if mode in ('drift','crack'):y=-offset
        lean=.17+.17*strike-.19*windup-.29*retreat*4
        low=.065+.055*sin(t*4+s)+impact*.13
        if mode in ('rise','kneel','slam','duck','drop','stand'):
            low+=.435*({'rise':1-ease(k*1.43),'stand':1-ease(k*2),'kneel':ease(k*2)}.get(mode,sin(k*pi*2)**4))*(1 if s==focus or mode=='slam' else .12)
        boot=strike if mode in ('kick','sweep') and attack==s else 0
        if close:low=0;lean=.07
        if mode in ('stand','shield','storm'):d=.89;lean=.05
        reach=strike
        if hits and not lock and mode not in ('storm','shield','drop','pulse','crack'):
            reach=contact(dt,s==attack,window)
            if s!=attack:
                lean=.07-.42*response
                low+=.17*reach
            if mode in ('kick','sweep') and s==attack:reach=0
        if mode=='drift':
            turn=ease(k/LAND)
            d+=.45*turn
            y+=bounce(age)
            push(s*d,y+1-.52*turn,0,s*(81*turn+7*recoil(age)),Z)
            move(-s*d,-y-1,0)

        sentinel(s,s*d,y,lean,low,t*10+s if moving else 0,boot,target,reach,k,mode,windup if s==attack else 0,mode=='silence' and s==1,plant=s*1.06 if mode in ('cross','counter','kick','block','combo','slash','duck') else None)
        if mode=='drift':pop()
    o.glPopAttrib()
    if mode=='drift' and age>=0:
        for s in (-1,1):
            push(s*1.51,-8,0);shadow(0,0,2.45,1.16);pop()
            if age<1.22:
                blend(True)
                for j in range(14):
                    a=j*2.4
                    r=(.09+age*.53)
                    ball_a(s*1.51+cos(a)*age*2,-7.88+age*(.36+j%4*.16),sin(a)*age,r*2,r,r,'ac886a',.46*(1-age/1.22))
                end_blend()
    if lock and mode=='lock':blast(target,t%.46,.26,seed)
    if mode in ('lock','rip','pulse'):
        unlit();blend(True)
        for j in range(4):
            ang=t*11+j*1.7
            arc_end=add(target,(.28*cos(ang),.24*sin(ang*1.3),.22*sin(ang)))
            rod_a(target,arc_end,.014,ice if j%2 else 'ffffea',.72,.005,6)
        ball_a(*target,.16,.16,.16,ice,.35)
        end_blend();lit()
    if hits:blast(target,dt,.63 if mode not in ('slam','crack','storm') else 1.19,n)
    if mode=='crack' or mode=='drift':
        for j in range(32):
            age=max(0,t-(0 if mode=='drift' else dur*.22)-j%6*.05)
            if age<1.9:
                push(sin(j*8)*(1+age*2),max(.02,age*(2+j%7)-5*age**2),cos(j*4)*(1+age),age*311,Z)
                box(0,0,0,.13+j%4*.04,.12,.18,gun);pop()
    if mode in ('shield','storm','pulse','crack'):
        for j in range(6):
            age=(t+.19*j)%1.34
            x=sin(j*14)*3
            if age<.32:
                unlit();beam((x,8,-8),(x,8-23*age,-8+20*age),.034,hot);lit()
            blast((x,.1,-1.6),age-.32,.99,j)
    if mode in ('wake','rise','pulse','stand','core'):
        unlit()
        for j in range(9):
            a=t*1.4+j*2.4
            ball(1.48*cos(a),2*((k+j*.143)%1),.72*sin(a),.022,.032,.022,ice)
        lit()
    return finish()
