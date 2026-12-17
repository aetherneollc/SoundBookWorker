import numpy as np, wave
from local_voice import voice
import subprocess, imageio_ffmpeg
R=44100

def fit(a,dur):
    speed=len(a)/((dur-.48)*R)
    if speed<=1:return a
    data=subprocess.check_output([imageio_ffmpeg.get_ffmpeg_exe(),'-v','error','-f','f32le',
        '-ac','1','-ar',str(R),'-i','pipe:0','-af',f'atempo={speed:.5f}','-f','f32le','pipe:1'],
        input=a.astype('<f4').tobytes())
    return np.frombuffer(data,dtype='<f4')

mouth={}
def score(rows,folder):
    print('合成配乐与音效',flush=True)
    mouth.clear()
    mix=np.zeros((sum(r[0] for r in rows)*R,2),dtype=np.float32)
    rng=np.random.default_rng(88)
    def put(t,a,p=0):
        b=mix[round(t*R):round(t*R)+len(a)]
        b+=a[:len(b),None]*[1-p,1+p]
    def tone(t,hz,vol,d=2,p=0):
        x=np.arange(int(R*d))/R
        phase=6.283185*x*hz
        put(t,vol*(np.sin(phase)+.22*np.sin(phase*2.003))*np.exp(-4*x/d)*(1-np.exp(-90*x))*np.minimum(1,(d-x)*10),p)
    t=0
    for i,(dur,cam,name,line,power,pulse,boat,sun,rain,fx) in enumerate(rows):
        x=np.arange(dur*R)/R
        noise=rng.normal(size=len(x))
        cs=np.concatenate(([0.0],np.cumsum(noise,dtype=np.float64)))
        idx=np.arange(len(noise))
        wind=((cs[np.minimum(len(noise),idx+46)]-cs[np.maximum(0,idx-44)])/90.0).astype(np.float32)
        put(t,(wind+.07*rain*noise)*(.05+.11*rain)*(.8-.3*np.cos(2*x)))
        chord=[[146.83,220,349.23],[116.54,174.61,293.66],[130.81,196,329.63],[110,164.81,261.63]][i%4]
        if sun>.5:chord=[146.83,220,369.99]
        if cam!='dark':
            for k,h in enumerate(chord):
                tone(t+k*.28,h,.048,5,k*.22-.22)
                if sun or i<2:tone(t+1.6+k*.48,h*2,.033,3)
        if cam in ('wheel','tail','reverse','side','dash','radio','gate','under'):
            for beat in range(2*dur):
                when=t+.5*beat
                tone(when,55 if beat%4 else 73,.102,.42)
                tone(when+.25,220 if beat%3 else 293,.042,.16,.3)
                put(when+.25,noise[:2400]*np.linspace(.027,0,2400),-.3)
        if cam in ('give','return','credits'):
            for j,h in enumerate([440,587,659,740] if cam!='credits' else [740,659,440,587]):
                tone(t+j*.65,h,.045,2.6)
        if fx=='knock':
            for s in [.45,.86,1.9]:
                tone(t+s,181,.23,.28)
                tone(t+s,440,.08,.4)
        if fx in ('horn','engine','low','rope'):
            tone(t+.2,73,.14,4)
            tone(t+.2,110,.08,3)
        if fx in ('off','bell','alarm','warm'):
            for k,h in enumerate([587,880,740] if fx in ('bell','warm') else [440,330,220]):
                tone(t+.18*k,h,.085,.9)
        if fx=='static':put(t,noise[:7800]*.037)
        if pulse:
            tone(t+.25,55,.34,2)
            tone(t+.25,1175,.14,2.7)
            put(t,wind*.75*np.exp(-((x-.55)/.39)**2))
        if fx=='steps':
            from gait import contacts
            steps = contacts(rows,i) if cam in ('sprint','load','relay') else (
                (j/3,j%2,1.) for j in range(dur*3))
            for dt,side,scale in steps:
                level=.62 if scale<1 else .88
                tone(t+dt,98/scale,.16,.24*level,(-1)**side*.22)
                put(t+dt,noise[:3900]*np.linspace(.045*level,0,3900))
        if fx in ('engine','drive','brake','alarm'):
            rev=63+16*np.sin(3*x)+9*x if fx=='engine' else (92-17*x if fx=='brake' else 89+6*np.sin(3*x))
            phase=2*np.pi*np.cumsum(rev)/R
            put(t,(.084*np.sin(phase)+.04*np.sin(phase*2.05)+.18*wind)*np.minimum(1,15*np.minimum(x,dur-x)))
        if cam=='gate':
            for j in range(11):
                tone(t+.31*j,178,.093,.19)
                put(t+.31*j,noise[:3000]*np.linspace(.045,0,3000))
        if fx=='impact':
            tone(t+.14,51,.39,2)
            tone(t+.16,167,.22,1.2)
            put(t,noise*.11*np.exp(-5*x))
        if fx=='pump':
            for j in range(5):tone(t+j*.53,130+40*j,.124,.33)
        if fx in ('water','pump'):
            put(t,noise*.019*(x>(dur*.48 if fx=='pump' else 0)))
            for j in range(45):tone(t+rng.uniform(dur*.5 if fx=='pump' else 0,dur),rng.uniform(420,1140),.035,.09)
        if fx=='score':
            from battle_score import battle
            battle(cam,t,dur,tone,put,noise,wind,x)
        spoken_name,spoken_line=name,line
        if fx=='score' and not spoken_line:
            from siege_plan import CUTS
            cut=CUTS.get(cam)
            if cut and cut[3]:
                spoken_name,spoken_line='旁白',cut[3]
        if spoken_line:
            a=voice(spoken_name,spoken_line,folder/f'{i}.wav')
            a=fit(a,dur)
            a=a*min(1.1,.145/max(.01,np.sqrt(np.mean(a*a))))
            if spoken_name=='小七':a=a*(.87+.13*np.sin(2*np.pi*37*np.arange(len(a))/R))
            if line:
                for frame_no in range(dur*24):
                    center=int((frame_no/24-.24)*R)
                    part=a[max(0,center-1350):max(0,center+1350)]
                    mouth[t*24+frame_no]=min(1.,float(np.sqrt(np.mean(part**2)))*4.9) if len(part) else 0.
            s0=round((t+.12)*R)
            s1=min(len(mix),round((t+.42)*R+len(a)))
            if s1>s0:
                env=np.full(s1-s0,0.55,dtype=np.float32)
                ramp=min(int(0.12*R),(s1-s0)//2)
                if ramp>0:
                    env[:ramp]=np.linspace(1.0,0.55,ramp,dtype=np.float32)
                    env[-ramp:]=np.linspace(0.55,1.0,ramp,dtype=np.float32)
                mix[s0:s1]*=env[:,None]
            put(t+.24,a*.92)
            put(t+.37,a*.028,.32)
        t+=dur
    mix[-2*R:]*=np.linspace(1,0,2*R)[:,None]
    with wave.open(str(folder/'score.wav'),'wb') as f:
        f.setparams((2,2,R,0,'NONE','NONE'))
        for j in range(0,len(mix),R):
            f.writeframes((np.tanh(mix[j:j+R])*32000).astype('<i2').tobytes())
