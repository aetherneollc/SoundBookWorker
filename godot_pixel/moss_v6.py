import json,os,sys,subprocess,shutil,wave,concurrent.futures
from pathlib import Path
import voice_lines as v
sys.path.insert(0,str(Path(__file__).resolve().parent.parent))
from renderer import synthesize as syn
import imageio_ffmpeg
root=Path('output/screenplays/v6_long').resolve()
out=root/'voice'
out.mkdir(parents=True,exist_ok=True)
cs=[{"text":s["caption"]} for s in json.loads((root/"cf_manifest.json").read_text("utf8"))["shots"]]
os.environ['MOSS_REPO']=str(v._moss_repo())
def one(w):
    work=root/f'moss{w}'
    work.mkdir(exist_ok=True)
    os.chdir(work)
    repo=Path(os.environ['MOSS_REPO'])
    sys.path.insert(0,str(repo))
    from onnx_tts_runtime import OnnxTtsRuntime
    rt=None
    for i in range(w,len(cs),4):
        text=cs[i]['text']
        f=v.CACHE/(v._key('moss','zh','Weiguo',text)+'.wav')
        if not f.is_file():
            if rt is None:rt=OnnxTtsRuntime(model_dir=repo/'models',thread_count=2,max_new_frames=500,execution_provider='cpu')
            syn.load_moss_runtime=lambda:rt
            doc=dict(language='zh',tts_engine='moss',audio_tracks=[dict(tts_text=text,tts_voice='Weiguo')])
            syn.synthesize_moss(work/'manifest.json',doc)
            shutil.copyfile(doc['audio_tracks'][0]['file'],f)
        t=v.wav_seconds(f)
        dest=out/f'{i}.wav'
        opts=['-af',f'atempo={t/4.65}'] if t>4.73 else []
        tmp=dest.with_suffix('.tmp.wav')
        subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(),'-loglevel','error','-y','-i',str(f),*opts,'-ar','48000','-ac','1',str(tmp)],check=True)
        assert v.wav_seconds(tmp)<=4.75
        tmp.replace(dest)
        print(i,t,v.wav_seconds(dest),flush=True)
if __name__=='__main__':
    with concurrent.futures.ProcessPoolExecutor(4) as pool:list(pool.map(one,range(4)))
