"""Offline MOSS only. One runtime per process and an immutable per-line cache."""
import os,sys,hashlib,tempfile,json
from functools import lru_cache
from pathlib import Path
import numpy as np
import soundfile as sf

HERE=Path(__file__).resolve().parent
CAST={'林遥':'Xiaoyu','沈砾':'Zhiming','守闸人':'Weiguo','旁白':'Yuewen','小七':'Junhao','巡检':'Yuewen','阿梨':'Xiaoyu','船长':'Weiguo'}
from director import PEOPLE
CAST.update({k:v["voice"] for k,v in PEOPLE.items()})
@lru_cache(None)
def runtime():
    options=[Path(os.environ['MOSS_REPO'])] if os.getenv('MOSS_REPO') else [p/'moss-tts-nano' for p in HERE.parents]
    repo=next((p for p in options if (p/'onnx_tts_runtime.py').exists() and (p/'models').exists()),None)
    if repo is None:raise RuntimeError('Set MOSS_REPO to the local moss-tts-nano folder with models/')
    sys.path.insert(0,str(repo))
    os.environ['HF_HUB_OFFLINE']='1'
    import onnxruntime as ort
    ort.disable_telemetry_events()
    from onnx_tts_runtime import OnnxTtsRuntime
    return OnnxTtsRuntime(model_dir=repo/'models',thread_count=4,max_new_frames=220,execution_provider='cpu')

usage={}
def voice(name,line,path):
    actor=CAST[name]
    key=hashlib.sha256((os.getenv('MOSS_VERSION','nano-v1')+'/'+actor+'/'+line).encode()).hexdigest()[:20]
    cache=HERE/'output'/'moss'
    cache.mkdir(exist_ok=True,parents=True)
    wav=cache/(key+'.wav')
    from reuse import good,seal
    if wav.exists() and not wav.with_suffix('.sha256').exists():
        try:
            data,sr=sf.read(wav)
            if len(data)>.25*sr and np.isfinite(data).all() and np.max(abs(data))>.001:seal(wav)
        except Exception:pass
    hit=good(wav)
    usage.setdefault(key,dict(actor=actor,hit=hit))
    if not hit and os.environ.get('MOSS_CACHE_ONLY')=='1':
        raise RuntimeError('仅缓存模式，缺少已校验的本地音频 '+key)
    if not hit:
        with tempfile.TemporaryDirectory(dir=cache) as tmp:
            dest=Path(tmp)/'line.wav'
            runtime().synthesize(text=line,voice=actor,output_audio_path=dest,
                sample_mode='fixed',do_sample=True,streaming=False,max_new_frames=220,
                voice_clone_max_text_tokens=65,enable_normalize_tts_text=True,enable_wetext=False)
            if sf.info(dest).duration<.25:raise ValueError('Empty speech')
            dest.replace(wav)
            seal(wav)
    a,sr=sf.read(wav,always_2d=True)
    a=a.mean(axis=1)
    peak=np.max(np.abs(a))
    if not np.isfinite(peak) or peak<.001:raise ValueError('Silent MOSS output')
    active=np.where(abs(a)>.01*peak)[0]
    a=a[max(0,active[0]-int(sr*.07)):active[-1]+int(sr*.14)]/peak
    print('MOSS',actor,key,round(len(a)/sr,2),flush=True)
    return np.interp(np.arange(0,len(a),sr/44100),np.arange(len(a)),a)
if __name__=='__main__':
    for row in json.loads((HERE/'west.json').read_text(encoding='utf-8-sig')):
        if row[3]:voice(row[2],row[3],None)
