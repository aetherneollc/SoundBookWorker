"""Recover the complete Breakwater timeline from verified local media only."""
from pathlib import Path
import hashlib, json, subprocess, wave
import imageio_ffmpeg
import numpy as np

ROOT = Path(__file__).resolve().parent / 'output'
BASE = ROOT / 'Breakwater'
OUT = ROOT / 'BreakwaterFinal'
FF = imageio_ffmpeg.get_ffmpeg_exe()
PATCHES = {
    12: ('Actors/12_', 0), 23: ('RunCheck/', 0), 24: ('RunCheck/', 120),
    58: ('Gallery/', 0), 59: ('Gallery/', 144), 61: ('Actors/61_', 0),
    96: ('RunCheck/', 192), 110: ('Actors/110_', 0), 111: ('Actors/111_', 0),
}


def local(*args):
    subprocess.run([FF, '-nostdin', '-v', 'error', '-xerror', '-y',
                    '-protocol_whitelist', 'file', *args], check=True, cwd=OUT)


def audio():
    def read(name):
        with wave.open(str(ROOT/name/'score.wav'), 'rb') as f:
            if (f.getframerate(), f.getnchannels(), f.getsampwidth()) != (44100,2,2):
                raise ValueError(name)
            return np.frombuffer(f.readframes(f.getnframes()),'<i2').reshape(-1,2)
    rate = 44100
    mix = read('Breakwater').copy()
    if len(mix)!=600*rate:
        raise ValueError('Unexpected soundtrack duration')
    for source, offset, dest, length in [('RunCheck',0,125,8),('Inertia',0,309,13),('RunCheck',8,514,4)]:
        new = read(source)[offset*rate:(offset+length)*rate].copy()
        old = mix[dest*rate:(dest+length)*rate]
        for a,b in [(new,old),(new[::-1],old[::-1])]:
            w = np.linspace(0,1,2205)[:,None]
            a[:2205] = w*a[:2205]+(1-w)*b[:2205]
        old[:] = new
    with wave.open(str(OUT/'mix.wav'),'wb') as f:
        f.setparams((2,2,rate,0,'NONE','NONE'))
        f.writeframes(mix.tobytes())


def assemble():
    OUT.mkdir(exist_ok=True)
    rows = json.loads((BASE/'plan.json').read_text(encoding='utf8'))['rows']
    clips = json.loads((BASE/'film.reuse.json').read_text())['clips']
    if len(rows)!=113 or len(clips)!=113 or sum(r[0] for r in rows)!=600:
        raise ValueError('Unexpected edit')
    lines=[]
    for i,(r,c) in enumerate(zip(rows,clips)):
        key = c['id']
        if r[1]!=c['shot'] or len(key)!=64 or any(x not in '0123456789abcdef' for x in key):
            raise ValueError(i)
        path = ROOT/'clips'/(key+'.mp4')
        if i in PATCHES:
            prefix,start=PATCHES[i]
            digits=4 if prefix=='Gallery/' else 3
            for j in range(start,start+r[0]*24):
                if not (ROOT/f'{prefix}{j:0{digits}}.jpg').is_file():
                    raise FileNotFoundError((i,j))
            path = OUT/f'shot{i}.mp4'
            local('-framerate','24','-start_number',str(start),'-i',str(ROOT/f'{prefix}%0{digits}d.jpg'),
                  '-frames:v',str(r[0]*24),'-vf','scale=out_range=tv,setparams=colorspace=unknown:range=unspecified','-pix_fmt','yuv420p',
                  '-c:v','libx264','-preset','veryfast','-crf','16','-an',path.name)
        elif hashlib.sha256(path.read_bytes()).hexdigest()!=path.with_suffix('.sha256').read_text():
            raise ValueError(path)
        lines.append("file '../"+path.relative_to(ROOT).as_posix()+"'")
    (OUT/'timeline.txt').write_text('\n'.join(lines)+'\n',encoding='ascii')
    audio()
    local('-f','concat','-safe','0','-i','timeline.txt','-protocol_whitelist','file','-i','mix.wav',
          '-c:v','copy','-c:a','aac','-b:a','128k','-movflags','+faststart','master.partial.mp4')
    (OUT/'master.partial.mp4').replace(OUT/'Breakwater-10min.mp4')


if __name__=='__main__':
    assemble()
