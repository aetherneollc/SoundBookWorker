from city import *
from main import ease
from signage import sign

def valve(t):
    box(0,1.31,0,1.16,2.62,.41,'356071')
    sign(0,2.16,.216,1.04,.372,'手动启闭','','8b331c')
    rod((0,1.34,0),(0,1.34,.57),.085,steel)
    push(0,1.34,.56,t,Z);scale(.815,.815,1)
    for j in range(24):
        a=j*pi/12;b=a+pi/12
        rod((.423*cos(a),.423*sin(a),0),(.423*cos(b),.423*sin(b),0),.032,fire)
        if j%6==0:rod((0,0,0),(.423*cos(a),.423*sin(a),0),.023,fire)
    rod((.423,0,0),(.423,0,.154),.048,ink)
    pop()

def gift(t,k,shot):
    close=shot=='give'
    if close:
        camera((.41-.82*k,1.34+.23*k,1.58+.56*k),(0,1.169,0),43)
    elif shot=='return':
        camera((-2.14+1.84*k,1.66,3.95-.86*k),(-.42,1.28,-.15),41)
    else:
        camera((1.64+2*k,1.63+1.82*k,4.2+4.77*k),(.35,1.23,-.19),43)
    street(306)
    push(-3.88,0,-2.15);gate(.0);pop()
    push(-1.23,0,-.89);valve(56);pop()
    sign(1.46,2.1,-1.34,1.84,.51,'西巷  /  值班室','','27475c')
    u=ease(k*1.65) if close else float(shot=='credits')
    x=.129-.258*u
    # One bucket. Each pair of hands follows its own side of the rim.
    height=1.131-.14*ease(k) if shot=='credits' else 1.131
    push(-.51,0,0,-90)
    human(t,reach=(.175,height,.51+x-.117-.202*(1-ease(3*k))*(shot=='return')),keeper=True)
    pop()
    push(.51,0,0,90)
    if shot=='credits':human(t,True,look=-14*k)
    else:human(t,True,reach=(.181,height/.93,(.51-x-.117-.31*ease(3*k-2)*close)/.93))
    pop()
    push(x,height,0)
    rod((0,-.329,0),(0,0,0),.165,'87989d',.228,32)
    rod((0,-.035,0),(0,.008,0),.235,'d6d9c9',sides=32)
    rod((0,.008,0),(0,.012,0),.217,blue,sides=32)
    for s in (-1,1):
        rod((.123*s,-.29,0),(.165*s,-.03,0),.024,steel)
    pop()
