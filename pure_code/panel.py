"""Local-only render queue. One fresh GL process per episode."""
import json,os,sys,threading,subprocess,queue,time,hashlib,webbrowser,re,logging
from pathlib import Path
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
import imageio_ffmpeg
from reuse import build,good
from episode import HERE,TEMPLATES,CASTS,compile_job
ROOT=Path(os.getenv('PURE_CODE_JOBS_DIR') or (HERE/'output'/'jobs')).resolve()
ROOT.mkdir(parents=True,exist_ok=True)
jobs=queue.Queue()
lock=threading.RLock()
cancelled=set()
active_job={'id':None,'proc':None}

def acquire_instance_lock(port,lock_dir=None):
    target_dir=Path(lock_dir) if lock_dir else ROOT.parent
    target_dir.mkdir(parents=True,exist_ok=True)
    lock_path=target_dir/f'panel-{port}.lock'
    fh=open(lock_path,'a+',encoding='utf8')
    try:
        fh.seek(0,os.SEEK_END)
        if fh.tell()==0:
            fh.write(' ')
            fh.flush()
        fh.seek(0)
        if os.name=='nt':
            import msvcrt
            msvcrt.locking(fh.fileno(),msvcrt.LK_NBLCK,1)
        else:
            import fcntl
            fcntl.flock(fh.fileno(),fcntl.LOCK_EX|fcntl.LOCK_NB)
        return fh
    except OSError:
        fh.close()
        raise RuntimeError(f'纯代码片场已在运行，请勿重复启动实例 (127.0.0.1:{port})')

def diagnose():
    options=[Path(os.environ['MOSS_REPO'])] if os.getenv('MOSS_REPO') else [p/'moss-tts-nano' for p in HERE.parents]
    moss_repo=next((p for p in options if (p/'onnx_tts_runtime.py').is_file() and (p/'models').is_dir()),None)
    moss_models=bool(moss_repo and (moss_repo/'models'/'MOSS-TTS-Nano-100M-ONNX').is_dir() and (moss_repo/'models'/'MOSS-Audio-Tokenizer-Nano-ONNX').is_dir())
    ffmpeg_ready=False
    try:ffmpeg_ready=Path(imageio_ffmpeg.get_ffmpeg_exe()).is_file()
    except Exception:ffmpeg_ready=False
    font_ready=Path('C:/Windows/Fonts/msyhbd.ttc').is_file()
    cache_only=os.getenv('MOSS_CACHE_ONLY')=='1'
    gemini=bool(os.getenv('GEMINI_API_KEY') and os.getenv('GEMINI_MODEL'))
    warnings=[]
    if not moss_repo:warnings.append('未检测到本地 MOSS 仓库 (MOSS_REPO / moss-tts-nano)')
    elif not moss_models:warnings.append('本地 MOSS models 子目录不完整')
    if not ffmpeg_ready:warnings.append('未检测到 imageio-ffmpeg 可执行文件')
    if not font_ready:warnings.append('未检测到微软雅黑粗体 C:/Windows/Fonts/msyhbd.ttc')
    return dict(
        moss_ready=bool(moss_repo and moss_models),
        moss_repo=str(moss_repo) if moss_repo else '',
        ffmpeg_ready=ffmpeg_ready,
        font_ready=font_ready,
        cache_only=cache_only,
        gemini=gemini,
        build=build()[:12],
        jobs_dir=str(ROOT),
        warnings=warnings,
    )

def get(p):return json.loads(p.read_text(encoding='utf8'))
def put(p,data):
    tmp=p.with_suffix('.tmp')
    tmp.write_text(json.dumps(data,ensure_ascii=False),encoding='utf8')
    os.replace(tmp,p)
def status(p,stage,message=''):
    with lock:
        put(p/'state.json',dict(id=p.name,style=get(p/'input.json')['style'],title=get(p/'input.json')['title'],stage=stage,message=message,time=time.time()))
def prepare(raw):
    raw=dict(raw)
    if raw.get('continue_from'):
        parent=raw['continue_from']
        if not re.fullmatch('[a-f0-9]{24}',parent) or raw['style']!='stage':raise ValueError('续集仅支持室内片场')
        previous=ROOT/parent
        if not (previous/'continuity.json').is_file():raise ValueError('找不到上集连续性记录')
        if describe(previous)['stage']!='done' or get(previous/'input.json')['style']!='stage':
            raise ValueError('请选择已完成的室内片场任务')
        raw['initial']=get(previous/'continuity.json')[-1]['after']
    return compile_job(raw)

def preview(raw):
    from director import track
    job=prepare(raw)
    rows=job['rows']
    from siege_plan import CUTS
    return dict(count=len(rows),seconds=sum(r[0] for r in rows),
        shots=[dict(camera=r[1],speaker=r[2],line=r[3],duration=r[0],
            **({'action':CUTS[r[1]][2],'chapter':CUTS[r[1]][4],'caption':CUTS[r[1]][3]} if r[1] in CUTS else {})) for r in rows],
        final=track(job['style'],rows,job['initial'])[-1]['after'])

def enqueue(raw):
    job=prepare(raw)
    key=hashlib.sha256(json.dumps([build(),job],sort_keys=True).encode()).hexdigest()[:24]
    path=ROOT/key
    with lock:
        if (path/'state.json').exists():
            state=describe(path)
            if state['stage'] not in ('failed','cancelled') and (state['stage']!='done' or good(path/'film.mp4')):return state
        cancelled.discard(key)
        path.mkdir(exist_ok=True)
        put(path/'input.json',job)
        status(path,'queued')
        jobs.put(path)
        return describe(path)

def cancel_job(job_id):
    if not re.fullmatch('[a-f0-9]{24}',str(job_id or '')):
        raise ValueError('任务 ID 无效')
    path=ROOT/job_id
    with lock:
        if not (path/'state.json').is_file():
            raise ValueError('任务不存在')
        state=describe(path)
        if state['stage'] not in ('queued','running'):
            raise ValueError('当前状态不可取消')
        cancelled.add(job_id)
        if state['stage']=='running' and active_job.get('id')==job_id and active_job.get('proc') is not None:
            try:active_job['proc'].kill()
            except OSError:pass
        status(path,'cancelled','已手动取消')
        return describe(path)

FILES=('input.json','plan.json','continuity.json','film.reuse.json','render.log','film.mp4')
def describe(p):
    try:
        state=get(p/'state.json')
        if not isinstance(state,dict) or state.get('id')!=p.name or state.get('stage') not in ('running','queued','done','failed','cancelled') or not isinstance(state.get('time'),(int,float)):
            raise ValueError('invalid state')
        state['files']=[name for name in FILES if (p/name).is_file()]
        current_build=build()
        inp=None
        if 'input.json' in state['files']:
            try:
                inp=get(p/'input.json')
                if not state.get('style') and isinstance(inp,dict):state['style']=inp.get('style','')
            except (OSError,ValueError,TypeError):inp=None
        if state['stage']=='done' and 'film.mp4' not in state['files']:
            state.update(stage='failed',message='成片缺失，请重试')
        if state['stage']=='done' and 'film.reuse.json' in state['files']:
            try:
                reuse_doc=get(p/'film.reuse.json')
                clips=reuse_doc['clips']
                state['reuse']=[sum(bool(c['hit']) for c in clips),len(clips)]
                if reuse_doc.get('version') and reuse_doc.get('version')!=current_build:
                    state['legacy']=True
            except (OSError,ValueError,TypeError,KeyError):pass
        if isinstance(inp,dict):
            expected=hashlib.sha256(json.dumps([current_build,inp],sort_keys=True).encode()).hexdigest()[:24]
            if expected!=p.name:state['legacy']=True
        if not state.get('style'):state['legacy']=True
        if state.get('legacy'):
            state['readonly_hint']='旧版构建产物（只读兼容，重新提交将按当前构建生成新任务）'
        return state
    except (OSError,ValueError,TypeError):
        return dict(id=p.name,title=p.name,stage='failed',time=0,message='状态损坏，请检查本地任务目录',files=[])

def listing():
    with lock:
        states=[describe(p.parent) for p in ROOT.glob('*/state.json') if re.fullmatch('[a-f0-9]{24}',p.parent.name)]
    return sorted(states,key=lambda s:-s['time'])

def recover():
    # An interrupted task may have been stopped deliberately. Never silently replay it.
    for state in reversed(listing()):
        if state['stage'] not in ('running','queued'):continue
        path=ROOT/state['id']
        try:
            fingerprint=hashlib.sha256(json.dumps([build(),get(path/'input.json')],sort_keys=True).encode()).hexdigest()[:24]
            if state['stage']=='running' or fingerprint!=path.name or os.getenv('MOSS_CACHE_ONLY')=='1':
                status(path,'failed','任务中断或环境已变更，检查日志后手动重试')
            else:jobs.put(path)
        except (OSError,ValueError,KeyError,TypeError):
            logging.exception('Invalid task %s',path.name)
            try:
                put(path/'state.json',dict(id=path.name,title=state.get('title',path.name),
                    style=state.get('style',''),stage='failed',time=time.time(),
                    message='无法恢复任务，请检查 input.json 并重新提交'))
            except OSError:
                logging.exception('Cannot update state %s',path.name)

def byte_range(value,size):
    if value is None:return 0,size-1
    match=re.fullmatch(r'bytes=(\d*)-(\d*)',value)
    if not match or not any(match.groups()):raise ValueError()
    if not match[1]:
        n=int(match[2])
        if n<=0:raise ValueError()
        return max(0,size-n),size-1
    start=int(match[1])
    end=min(size-1,int(match[2])) if match[2] else size-1
    if start>end:raise ValueError()
    return start,end

def worker():
    while True:
        path=jobs.get()
        try:
            with lock:
                if path.name in cancelled or describe(path)['stage']=='cancelled':
                    cancelled.discard(path.name)
                    continue
                status(path,'running','准备中')
            env=dict(os.environ,PYTHONIOENCODING='utf-8',PYTHONUTF8='1',
                     HF_HUB_OFFLINE='1',HF_HUB_DISABLE_TELEMETRY='1',DO_NOT_TRACK='1')
            for secret in ('GEMINI_API_KEY','GOOGLE_API_KEY','CLOUDFLARE_API_TOKEN','PURE_CODE_WORKER_TOKEN','CALLBACK_TOKEN'):
                env.pop(secret,None)
            with (path/'render.log').open('a',encoding='utf8') as log:
                with subprocess.Popen([sys.executable,'-u',str(HERE/'episode.py'),str(path)],cwd=HERE,
                      env=env,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,encoding='utf8',errors='replace') as proc:
                    with lock:
                        active_job['id']=path.name
                        active_job['proc']=proc
                    expired=threading.Event()
                    def stop(child=proc,event=expired):
                        event.set()
                        child.kill()
                    timer=threading.Timer(3600,stop)
                    timer.start()
                    try:
                        for line in proc.stdout:
                            log.write(line);log.flush()
                            with lock:
                                if path.name in cancelled:continue
                            if re.match(r'\d+/\d+ |MOSS |检查成片|合成对白|合成配乐',line):status(path,'running',line.strip())
                        rc=proc.wait()
                    finally:
                        timer.cancel()
                        with lock:
                            if active_job.get('id')==path.name:
                                active_job['id']=None
                                active_job['proc']=None
                    with lock:
                        if path.name in cancelled:
                            cancelled.discard(path.name)
                            status(path,'cancelled','已手动取消')
                            continue
                    if rc:raise RuntimeError('渲染超时，请缩短分集' if expired.is_set() else '生成失败，请查看日志后重试')
            status(path,'done')
        except Exception as e:
            with lock:
                if path.name in cancelled:
                    cancelled.discard(path.name)
                    try:status(path,'cancelled','已手动取消')
                    except Exception:logging.exception('Unable to persist cancel state')
                    continue
            try:status(path,'failed',str(e)[:200])
            except Exception:logging.exception('Unable to persist task error')
        finally:jobs.task_done()

class Handler(BaseHTTPRequestHandler):
    def send(self,obj,code=200,kind='application/json'):
        body=obj if isinstance(obj,bytes) else json.dumps(obj,ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header('Content-Type',kind+'; charset=utf-8')
        self.send_header('Cache-Control','no-store')
        self.send_header('X-Frame-Options','DENY')
        self.send_header('X-Content-Type-Options','nosniff')
        self.send_header('Content-Length',str(len(body)))
        self.end_headers();self.wfile.write(body)
    def allowed(self):
        return self.headers.get('Host')==f'127.0.0.1:{self.server.server_port}'
    def do_POST(self):
        if not self.allowed() or self.headers.get('Origin')!='http://'+self.headers['Host'] or self.headers.get_content_type()!='application/json':
            return self.send_error(403)
        try:
            n=int(self.headers.get('Content-Length','0'))
            if not 1<=n<=100000:return self.send_error(413)
            data=json.loads(self.rfile.read(n))
            if not isinstance(data,dict):raise ValueError('请求必须为 JSON 对象')
            if self.path=='/preview':return self.send(preview(data))
            if self.path=='/plan':
                from scriptwriter import write
                return self.send(write(data))
            if self.path=='/jobs':return self.send(enqueue(data),202)
            m=re.fullmatch(r'/jobs/([a-f0-9]{24})/cancel',self.path)
            if m:return self.send(cancel_job(m[1]))
            return self.send_error(404)
        except (ValueError,TypeError,KeyError) as exc:self.send({'error':str(exc)[:190]},400)
        except Exception:self.send({'error':'服务请求失败，请检查本机配置、模型连接和任务文件'},502)
    def do_GET(self):
        if not self.allowed():return self.send_error(403)
        if self.path=='/':return self.send((HERE/'panel.html').read_bytes(),kind='text/html')
        if self.path=='/templates':
            diag=diagnose()
            return self.send(dict(templates=TEMPLATES,cast=CASTS,cache_only=diag['cache_only'],gemini=diag['gemini'],diagnostics=diag))
        if self.path=='/jobs':return self.send(listing())
        m=re.fullmatch(r'/jobs/([a-f0-9]{24})/([^/]+)',self.path)
        if not m or m[2] not in FILES:return self.send_error(404)
        path=ROOT/m[1]/m[2]
        if not path.is_file():return self.send_error(404)
        if m[2]!='film.mp4':return self.send(path.read_bytes(),kind='text/plain')
        if describe(path.parent)['stage']!='done':return self.send_error(409)
        size=path.stat().st_size
        r=self.headers.get('Range')
        try:start,end=byte_range(r,size)
        except ValueError:
            self.send_response(416)
            self.send_header('Content-Range',f'bytes */{size}')
            self.end_headers()
            return
        self.send_response(206 if r else 200)
        self.send_header('Content-Type','video/mp4')
        self.send_header('Accept-Ranges','bytes')
        if r:self.send_header('Content-Range',f'bytes {start}-{end}/{size}')
        self.send_header('Content-Length',str(end-start+1));self.end_headers()
        with path.open('rb') as f:
            f.seek(start)
            while start<=end:
                chunk=f.read(min(end-start+1,65536))
                if not chunk:break
                self.wfile.write(chunk);start+=len(chunk)

if __name__=='__main__':
    port=18754
    if '--port' in sys.argv:
        idx=sys.argv.index('--port')
        if idx+1<len(sys.argv):port=int(sys.argv[idx+1])
    try:
        _instance_lock=acquire_instance_lock(port)
        server=ThreadingHTTPServer(('127.0.0.1',port),Handler)
    except (RuntimeError,OSError) as exc:
        print(f'纯代码片场已在运行，请勿重复启动实例 (127.0.0.1:{port}): {exc}',file=sys.stderr,flush=True)
        sys.exit(1)
    diag=diagnose()
    print(f"diag moss={diag['moss_ready']} ffmpeg={diag['ffmpeg_ready']} font={diag['font_ready']} build={diag['build']} jobs={diag['jobs_dir']}",flush=True)
    for w in diag['warnings']:print('WARN:',w,flush=True)
    recover()
    threading.Thread(target=worker,daemon=True).start()
    print(f'http://127.0.0.1:{port}',flush=True)
    if '--no-open' not in sys.argv:webbrowser.open(f'http://127.0.0.1:{port}')
    server.serve_forever()
