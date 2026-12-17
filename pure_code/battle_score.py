"""Tempo, Foley and per-hit transients share their contact times with the fight rig."""
from siege_plan import CUTS,cues,KINDS
import numpy as np
def battle(cam,t,dur,tone,put,noise,wind,x):
    zone,index,mode,_,_=CUTS[cam]
    fast=mode in KINDS or mode in ('salvo','bank','hunt','fire','strike','burst','dive','volley')
    beat=.375 if fast else .625
    base=[73.42,65.41,58.27,55,49,55,58.27,65.41,73.42][zone]
    notes=(0,7,12,15,14,12,7,5) if zone!=8 else (0,7,12,16,19,16,14,12)
    for j in range(int(dur/beat)):
        when=t+j*beat
        h=base*2**(notes[(j+index)%8]/12)
        tone(when,h*(2 if index%3 else 1),.043,.91,.38*np.sin(j*1.35))
        if j%4==0:
            tone(when,base,.102,beat*4)
            tone(when,1.5*base,.048,beat*3)
        if fast:
            tone(when,51 if j%2==0 else 82,.134,.27)
            put(when,noise[:4300]*np.exp(-x[:4300]*51)*.061)
    if mode not in KINDS:
        put(t,.18*wind+.034*np.sin(6.283*(139*x-5*x*x))*np.sin(np.pi*x/dur)**2)
    for j,rel in enumerate(cues(mode,dur,zone*10+index)):
        pan=(-1)**j*.42
        when=t+rel
        metal=mode in KINDS
        tone(when,49+8*(j%3),.36,.74,pan)
        tone(when,837 if metal else 118,.108,.39,-pan)
        tone(when,1361 if metal else 242,.06,.62,pan)
        put(when,noise*.199*np.exp(-x*(25 if metal else 11)),pan)
        put(when-.19,wind*.78*np.exp(-((x-.12)/.055)**2),-pan)
