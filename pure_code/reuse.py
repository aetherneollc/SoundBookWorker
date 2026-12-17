"""Content-addressed clips, verified before reuse. Audio is always remixed."""
from pathlib import Path
from hashlib import sha256
import os,json,subprocess,uuid
import imageio_ffmpeg
HERE=Path(__file__).resolve().parent
FF=imageio_ffmpeg.get_ffmpeg_exe()

def digest(value):
    return sha256(json.dumps(value,sort_keys=True,ensure_ascii=False).encode()).hexdigest()
def file_hash(p):
    h=sha256()
    with p.open('rb') as f:
        for block in iter(lambda:f.read(1048576),b''):h.update(block)
    return h.hexdigest()
def build():
    files=[p for p in sorted(HERE.iterdir()) if p.suffix in ('.py','.frag','.json','.glb') and not p.name.startswith('test_') and p.name not in {'panel.py','scriptwriter.py','plan.py','pack_breakwater.py'}]
    return digest([(p.name,file_hash(p)) for p in files]+[os.getenv('MOSS_VERSION','nano-v1')])
def good(path):
    check=path.with_suffix('.sha256')
    return path.is_file() and check.is_file() and check.read_bytes()==file_hash(path).encode()
def seal(path):
    path.with_suffix('.sha256').write_bytes(file_hash(path).encode())

class Clips:
    def __init__(self,folder):
        self.folder=folder
        self.cache=HERE/'output'/'clips'
        self.cache.mkdir(parents=True,exist_ok=True)
        self.items=[]
        self.version=build()
        self.proc=None
    def start(self,params):
        key=digest([self.version,params])
        self.dest=self.cache/(key+'.mp4')
        hit=good(self.dest)
        self.items.append(dict(shot=params['row'][1],id=key,hit=hit))
        if not hit:
            self.tmp=self.folder/(uuid.uuid4().hex+'.mp4')
            self.proc=subprocess.Popen([FF,'-v','error','-f','rawvideo','-pix_fmt','rgb24','-s','1280x720',
                '-r','24','-i','-','-an','-c:v','libx264','-preset','veryfast','-crf','16','-pix_fmt','yuv420p',str(self.tmp)],stdin=subprocess.PIPE)
        return hit
    def close(self,commit):
        if self.proc is None:return
        p=self.proc
        self.proc=None
        try:p.stdin.close()
        finally:rc=p.wait()
        if commit:
            if rc:raise RuntimeError('编码镜头失败')
            self.tmp.replace(self.dest)
            seal(self.dest)
    def mux(self,out):
        manifest=self.folder/'concat.txt'
        manifest.write_text(''.join("file '"+Path(os.path.relpath(self.cache/(x['id']+'.mp4'),self.folder)).as_posix()+"'\n" for x in self.items),encoding='utf8')
        subprocess.run([FF,'-v','error','-f','concat','-safe','0','-i',str(manifest),'-i',str(self.folder/'score.wav'),
            '-c:v','copy','-c:a','aac','-movflags','faststart',str(self.folder/'film.mp4')],check=True)
        (self.folder/'film.mp4').replace(out)
        seal(out)
        out.with_suffix('.reuse.json').write_text(json.dumps(dict(version=self.version,clips=self.items),indent=2),encoding='utf8')
