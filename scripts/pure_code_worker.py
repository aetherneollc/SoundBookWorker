"""Outbound-only paired local worker for SoundBookCF pure-code jobs."""
import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PURE_CODE_DIR = ROOT / 'pure_code'
if str(PURE_CODE_DIR) not in sys.path:
    sys.path.insert(0, str(PURE_CODE_DIR))

from episode import compile_job  # noqa: E402
from reuse import build as current_build, file_hash, good  # noqa: E402


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class HttpErrorStatus(RuntimeError):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


class LeaseAborted(RuntimeError):
    pass


def _opener():
    return urllib.request.build_opener(_NoRedirect())


def _api_request(base_url: str, token: str, method: str, path: str, *, json_body=None, raw_body=None, headers=None, timeout=30):
    url = base_url.rstrip('/') + path
    req_headers = {'Authorization': f'Bearer {token}', 'User-Agent': 'SoundBookPureCodeWorker/1.0'}
    if headers:
        req_headers.update(headers)
    data = None
    if json_body is not None:
        data = json.dumps(json_body, ensure_ascii=False).encode('utf8')
        req_headers['Content-Type'] = 'application/json'
    elif raw_body is not None:
        data = raw_body
        req_headers.setdefault('Content-Type', 'application/octet-stream')
    req = urllib.request.Request(url, data=data, headers=req_headers, method=method)
    try:
        with _opener().open(req, timeout=timeout) as resp:
            raw = resp.read(2_000_000)
            return json.loads(raw.decode('utf8')) if raw else {}
    except urllib.error.HTTPError as exc:
        body = ''
        try:
            body = exc.read(4000).decode('utf8', errors='replace')
            parsed = json.loads(body)
            msg = str(parsed.get('error') or body)
        except Exception:
            msg = body or f'HTTP {exc.code}'
        raise HttpErrorStatus(exc.code, msg[:300]) from None


def _child_env():
    env = dict(
        os.environ,
        PYTHONIOENCODING='utf-8',
        PYTHONUTF8='1',
        HF_HUB_OFFLINE='1',
        HF_HUB_DISABLE_TELEMETRY='1',
        DO_NOT_TRACK='1',
    )
    for secret in ('PURE_CODE_WORKER_TOKEN', 'GEMINI_API_KEY', 'GOOGLE_API_KEY', 'CLOUDFLARE_API_TOKEN', 'CALLBACK_TOKEN'):
        env.pop(secret, None)
    return env


def _compute_local_hash(payload: dict) -> tuple[dict, str]:
    compiled = compile_job(payload)
    key = hashlib.sha256(json.dumps([current_build(), compiled], sort_keys=True).encode()).hexdigest()[:24]
    return compiled, key


def _read_metrics(job_dir: Path, style: str):
    reuse_doc = json.loads((job_dir / 'film.reuse.json').read_text(encoding='utf8'))
    clips = reuse_doc.get('clips') or []
    voices = reuse_doc.get('voices') or {}
    frames = int(reuse_doc.get('frames') or 0)
    continuity_after = None
    cont_path = job_dir / 'continuity.json'
    if style == 'stage' and cont_path.is_file():
        cont = json.loads(cont_path.read_text(encoding='utf8'))
        if isinstance(cont, list) and cont:
            continuity_after = cont[-1].get('after')
    return {
        'reuse_hits': sum(1 for c in clips if c.get('hit')),
        'reuse_total': len(clips),
        'voice_hits': sum(1 for v in voices.values() if v.get('hit')),
        'voice_total': len(voices),
        'duration_s': round(frames / 24.0, 2) if frames > 0 else None,
        'continuity_after': continuity_after,
    }


def _upload_mp4(base_url: str, token: str, job_id: str, lease_id: str, mp4_path: Path, chunk_size: int):
    total_bytes = mp4_path.stat().st_size
    sha256 = file_hash(mp4_path)
    status = _api_request(
        base_url,
        token,
        'GET',
        f'/api/pure-code/worker/jobs/{job_id}/upload?lease_id={urllib.parse.quote(lease_id)}',
        timeout=30,
    )
    offset = int(status.get('next_offset') or 0)
    if status.get('sha256') and status.get('sha256') != sha256:
        offset = 0

    with mp4_path.open('rb') as fh:
        while offset < total_bytes:
            fh.seek(offset)
            chunk = fh.read(chunk_size)
            if not chunk:
                break
            headers = {
                'X-Lease-Id': lease_id,
                'X-Upload-Offset': str(offset),
                'X-Total-Bytes': str(total_bytes),
                'X-File-Sha256': sha256,
            }
            for attempt in range(4):
                try:
                    res = _api_request(
                        base_url,
                        token,
                        'PUT',
                        f'/api/pure-code/worker/jobs/{job_id}/upload',
                        raw_body=chunk,
                        headers=headers,
                        timeout=60,
                    )
                    offset = int(res.get('next_offset') or (offset + len(chunk)))
                    break
                except HttpErrorStatus as exc:
                    if exc.status in (400, 401, 403):
                        raise
                    if exc.status == 409:
                        # Either lease lost/cancelled OR offset mismatch after dropped response
                        refreshed = _api_request(
                            base_url,
                            token,
                            'GET',
                            f'/api/pure-code/worker/jobs/{job_id}/upload?lease_id={urllib.parse.quote(lease_id)}',
                            timeout=30,
                        )
                        offset = int(refreshed.get('next_offset') or 0)
                        break
                    if attempt >= 3:
                        raise
                    time.sleep(0.5 * (attempt + 1))
                except (OSError, urllib.error.URLError, TimeoutError):
                    if attempt >= 3:
                        raise
                    time.sleep(0.5 * (attempt + 1))
                    refreshed = _api_request(
                        base_url,
                        token,
                        'GET',
                        f'/api/pure-code/worker/jobs/{job_id}/upload?lease_id={urllib.parse.quote(lease_id)}',
                        timeout=30,
                    )
                    offset = int(refreshed.get('next_offset') or 0)
                    break


def process_once(
    base_url: str,
    token: str,
    *,
    jobs_dir: Path | None = None,
    chunk_size: int = 2_097_152,
    episode_script: Path | None = None,
) -> bool:
    jobs_root = (jobs_dir or Path(os.getenv('PURE_CODE_JOBS_DIR') or (PURE_CODE_DIR / 'output' / 'jobs'))).resolve()
    jobs_root.mkdir(parents=True, exist_ok=True)
    claim = _api_request(base_url, token, 'POST', '/api/pure-code/worker/claim', json_body={}, timeout=30)
    if not claim.get('claimed'):
        return False

    job = claim['job']
    job_id = job['id']
    lease_id = claim['lease_id']
    payload = claim['payload']
    hb_seq = 0

    def heartbeat(stage: str, message: str, *, status_name: str | None = None, local_hash: str | None = None, metrics: dict | None = None):
        nonlocal hb_seq
        hb_seq += 1
        body = {
            'lease_id': lease_id,
            'report_key': f'{job_id}:{lease_id}:hb:{hb_seq}',
            'stage': stage,
            'message': message[:190],
        }
        if status_name:
            body['status'] = status_name
        if local_hash:
            body['local_content_hash'] = local_hash
        if metrics:
            for k in ('reuse_hits', 'reuse_total', 'voice_hits', 'voice_total'):
                if metrics.get(k) is not None:
                    body[k] = metrics[k]
        try:
            _api_request(base_url, token, 'POST', f'/api/pure-code/worker/jobs/{job_id}/heartbeat', json_body=body, timeout=20)
        except HttpErrorStatus as exc:
            if exc.status in (404, 409):
                raise LeaseAborted(str(exc)) from None
            raise

    try:
        compiled, local_hash = _compute_local_hash(payload)
        job_dir = jobs_root / local_hash
        job_dir.mkdir(parents=True, exist_ok=True)
        (job_dir / 'input.json').write_text(json.dumps(compiled, ensure_ascii=False), encoding='utf8')
        heartbeat('running', '本机已校验剧本，准备渲染', local_hash=local_hash)

        mp4_path = job_dir / 'film.mp4'
        reuse_path = job_dir / 'film.reuse.json'
        if not (good(mp4_path) and reuse_path.is_file()):
            script = str((episode_script or (PURE_CODE_DIR / 'episode.py')).resolve())
            with (job_dir / 'render.log').open('a', encoding='utf8') as log:
                with subprocess.Popen(
                    [sys.executable, '-u', script, str(job_dir)],
                    cwd=PURE_CODE_DIR,
                    env=_child_env(),
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    encoding='utf8',
                    errors='replace',
                ) as proc:
                    stop_event = threading.Event()
                    abort_flag = threading.Event()

                    def pinger():
                        while not stop_event.wait(15.0):
                            try:
                                heartbeat('running', '渲染进行中', local_hash=local_hash)
                            except LeaseAborted:
                                abort_flag.set()
                                proc.kill()
                                return
                            except Exception:
                                pass

                    ping_thread = threading.Thread(target=pinger, daemon=True)
                    ping_thread.start()
                    try:
                        assert proc.stdout is not None
                        for line in proc.stdout:
                            log.write(line)
                            log.flush()
                            if re.match(r'\d+/\d+ |MOSS |检查成片|合成对白', line):
                                heartbeat('running', line.strip(), local_hash=local_hash)
                        rc = proc.wait()
                    except LeaseAborted:
                        proc.kill()
                        proc.wait()
                        raise
                    finally:
                        stop_event.set()
                        ping_thread.join(timeout=2)
                    if abort_flag.is_set():
                        raise LeaseAborted('云端任务已取消或租约失效')
                    if rc != 0:
                        raise RuntimeError('本机纯代码渲染失败，请查看本机日志')

        metrics = _read_metrics(job_dir, job['style'])
        if job.get('upload_authorized'):
            heartbeat('uploading', '正在回传成片至 R2 MEDIA', status_name='uploading', local_hash=local_hash, metrics=metrics)
            _upload_mp4(base_url, token, job_id, lease_id, mp4_path, chunk_size)

        complete_body = {
            'lease_id': lease_id,
            'report_key': f'{job_id}:{lease_id}:complete',
            'local_content_hash': local_hash,
            **{k: v for k, v in metrics.items() if v is not None},
        }
        for attempt in range(3):
            try:
                _api_request(base_url, token, 'POST', f'/api/pure-code/worker/jobs/{job_id}/complete', json_body=complete_body, timeout=30)
                break
            except (OSError, urllib.error.URLError, TimeoutError):
                if attempt >= 2:
                    raise
                time.sleep(0.5 * (attempt + 1))
        return True
    except LeaseAborted:
        return True
    except Exception as exc:
        try:
            _api_request(
                base_url,
                token,
                'POST',
                f'/api/pure-code/worker/jobs/{job_id}/fail',
                json_body={
                    'lease_id': lease_id,
                    'report_key': f'{job_id}:{lease_id}:fail',
                    'error': str(exc)[:300],
                    'retryable': False,
                },
                timeout=20,
            )
        except Exception:
            pass
        return True


def main():
    parser = argparse.ArgumentParser(description='SoundBookCF paired pure-code local worker')
    parser.add_argument('--server', default=os.getenv('SOUNDBOOK_CF_URL', 'http://127.0.0.1:8788'))
    parser.add_argument('--token', default=os.getenv('PURE_CODE_WORKER_TOKEN', ''))
    parser.add_argument('--jobs-dir', type=Path, default=None)
    parser.add_argument('--chunk-size', type=int, default=2_097_152)
    parser.add_argument('--poll-seconds', type=float, default=5.0)
    parser.add_argument('--once', action='store_true')
    args = parser.parse_args()
    if not args.token:
        print('Missing worker token (--token or PURE_CODE_WORKER_TOKEN)', file=sys.stderr)
        sys.exit(2)
    while True:
        did = process_once(args.server, args.token, jobs_dir=args.jobs_dir, chunk_size=args.chunk_size)
        if args.once:
            break
        if not did:
            time.sleep(args.poll_seconds)


if __name__ == '__main__':
    main()
