"""Unit tests for scripts/pure_code_worker.py against a local mock HTTP server."""
import hashlib
import json
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parents[1] / 'scripts'
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import pure_code_worker as worker  # noqa: E402
from reuse import seal  # noqa: E402


class CloudWorkerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.jobs_dir = Path(self.tmp.name) / 'jobs'
        self.jobs_dir.mkdir()
        self.fake_ep = Path(self.tmp.name) / 'fake_ep.py'
        self.fake_ep.write_text(
            "import json, sys, time\n"
            "from pathlib import Path\n"
            "d = Path(sys.argv[1])\n"
            "print('1/2 0s depot', flush=True)\n"
            "mp4 = d / 'film.mp4'\n"
            "mp4.write_bytes(b'FAKE_MP4_' * 20)\n"
            "import hashlib; mp4.with_suffix('.sha256').write_bytes(hashlib.sha256(mp4.read_bytes()).hexdigest().encode())\n"
            "(d / 'film.reuse.json').write_text(json.dumps({'clips':[{'hit':True},{'hit':False}],'voices':{'v1':{'hit':True}},'frames':48}), encoding='utf8')\n"
            "(d / 'continuity.json').write_text(json.dumps([{'after':{'room':'depot','left':'沈砾','right':'林遥','owner':'林遥'}}]), encoding='utf8')\n",
            encoding='utf8',
        )

    def test_timeout_budget_and_reconciliation(self):
        film = self.jobs_dir / 'film.mp4'
        film.write_bytes(b'abcdef')
        def outage(base, token, method, *args, **kwargs):
            if method == 'GET':
                return {'next_offset': 0}
            raise TimeoutError()
        with patch.object(worker, '_api_request', side_effect=outage) as req, patch.object(worker.time, 'sleep'):
            with self.assertRaises(TimeoutError):
                worker._upload_mp4('local', 'token', 'j', 'l', film, 3)
            self.assertEqual(req.call_count, 8)
        responses = [{'next_offset': 0}, TimeoutError(), {'next_offset': 3},
                     TimeoutError(), {'next_offset': 6, 'uploaded': True}]
        with patch.object(worker, '_api_request', side_effect=responses) as req, patch.object(worker.time, 'sleep'):
            worker._upload_mp4('local', 'token', 'j', 'l', film, 3)
            self.assertEqual([c.kwargs['raw_body'] for c in req.call_args_list if 'raw_body' in c.kwargs],
                             [b'abc', b'def'])

    def test_unverified_mux_is_not_a_cache_hit(self):
        claim = {'claimed': True, 'lease_id':'l', 'job':{'id':'j','style':'stage'},
                 'payload':{'style':'stage','title':'测试','text':'[depot]沈砾：测试。'}}
        _, key = worker._compute_local_hash(claim['payload'])
        folder = self.jobs_dir / key
        folder.mkdir()
        film = folder / 'film.mp4'
        film.write_bytes(b'unverified')
        seal(film)
        (folder/'film.reuse.json').write_text('{"clips":[{"hit":false}]}')
        with patch.object(worker,'_api_request',side_effect=[claim,{}, {}, {}, {}]) as req:
            worker.process_once('local','token',jobs_dir=self.jobs_dir,episode_script=self.fake_ep)
            self.assertTrue(req.call_args.args[3].endswith('/complete'))
            self.assertEqual(req.call_args.kwargs['json_body']['duration_s'],2)
            self.assertNotEqual(film.read_bytes(),b'unverified')

    def test_hung_renderer(self):
        self.fake_ep.write_text('import time; time.sleep(30)', encoding='utf8')
        claim = {'claimed': True, 'lease_id':'l', 'job':{'id':'j','style':'stage'},
                 'payload':{'style':'stage','title':'测试','text':'[depot]沈砾：测试。'}}
        with patch.object(worker,'_api_request',side_effect=[claim,{},{}]) as req:
            worker.process_once('local','token',jobs_dir=self.jobs_dir,episode_script=self.fake_ep,render_timeout=0.2)
            self.assertTrue(req.call_args.args[3].endswith('/fail'))
            self.assertIn('超',req.call_args.kwargs['json_body']['error'])
            self.assertFalse(req.call_args.kwargs['json_body']['retryable'])

    def test_poll_backoff(self):
        with patch.object(worker, 'process_once', side_effect=[TimeoutError(),worker.HttpErrorStatus(503,'busy'),False,SystemExit()]), \
                patch.object(worker.time,'sleep') as sleep, patch.object(sys,'argv',['worker','--token','fake']):
            with self.assertRaises(SystemExit):
                worker.main()
            self.assertEqual([c.args[0] for c in sleep.call_args_list],[1,2,5])

    def _start_server(self, state):
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def _send(self, code, obj):
                raw = json.dumps(obj).encode('utf8')
                self.send_response(code)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_GET(self):
                if self.path.startswith('/api/pure-code/worker/jobs/') and '/upload' in self.path:
                    return self._send(200, {'next_offset': len(state['uploaded'])})
                self.send_error(404)

            def do_PUT(self):
                if self.path.startswith('/api/pure-code/worker/jobs/') and '/upload' in self.path:
                    n = int(self.headers.get('Content-Length', '0'))
                    chunk = self.rfile.read(n)
                    if state.get('drop_once') and len(state['uploaded']) > 0:
                        state['drop_once'] = False
                        return self._send(502, {'error': 'simulated drop'})
                    state['uploaded'].extend(chunk)
                    total = int(self.headers['X-Total-Bytes'])
                    return self._send(200, {'next_offset': len(state['uploaded']), 'completed': len(state['uploaded']) == total})
                self.send_error(404)

            def do_POST(self):
                n = int(self.headers.get('Content-Length', '0'))
                body = json.loads(self.rfile.read(n) or b'{}')
                if self.path == '/api/pure-code/worker/claim':
                    if state['claimed']:
                        return self._send(200, {'claimed': False})
                    state['claimed'] = True
                    return self._send(200, {
                        'claimed': True,
                        'lease_id': 'lease-1',
                        'job': {'id': 'job-1', 'style': 'stage', 'upload_authorized': state['upload_authorized']},
                        'payload': state['payload'],
                    })
                if self.path.endswith('/heartbeat'):
                    state['heartbeats'].append(body)
                    if state.get('cancel_on_hb'):
                        return self._send(409, {'error': 'cancelled'})
                    return self._send(200, {'ok': True})
                if self.path.endswith('/complete'):
                    state['completed'] = body
                    return self._send(200, {'ok': True})
                if self.path.endswith('/fail'):
                    state['failed'] = body
                    return self._send(200, {'ok': True})
                self.send_error(404)

        srv = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        return f'http://127.0.0.1:{srv.server_address[1]}'

    def test_authorized_chunked_resume_and_complete(self):
        state = {
            'claimed': False,
            'upload_authorized': True,
            'drop_once': True,
            'uploaded': bytearray(),
            'heartbeats': [],
            'payload': {'style': 'stage', 'title': '测试片', 'text': '[depot]沈砾：半桶。'},
        }
        url = self._start_server(state)
        did = worker.process_once(url, 'pcw_' + 'a' * 48, jobs_dir=self.jobs_dir, chunk_size=60, episode_script=self.fake_ep)
        self.assertTrue(did)
        self.assertIsNotNone(state.get('completed'))
        self.assertEqual(bytes(state['uploaded']), b'FAKE_MP4_' * 20)
        self.assertEqual(state['completed']['reuse_hits'], 1)
        self.assertEqual(state['completed']['reuse_total'], 2)

    def test_unauthorized_skips_upload_and_reuses_cache(self):
        payload = {'style': 'stage', 'title': '测试片', 'text': '[depot]沈砾：半桶。'}
        _, local_hash = worker._compute_local_hash(payload)
        d = self.jobs_dir / local_hash
        d.mkdir(parents=True)
        mp4 = d / 'film.mp4'
        mp4.write_bytes(b'CACHED_MP4')
        seal(mp4)
        (d / 'film.reuse.json').write_text(json.dumps({'clips': [{'hit': True}], 'voices': {'v1': {'hit': True}}, 'frames': 24}), encoding='utf8')
        (d / 'continuity.json').write_text(json.dumps([{'after': {'room': 'depot', 'left': '沈砾', 'right': '林遥', 'owner': '林遥'}}]), encoding='utf8')

        state = {'claimed': False, 'upload_authorized': False, 'uploaded': bytearray(), 'heartbeats': [], 'payload': payload}
        url = self._start_server(state)
        did = worker.process_once(url, 'pcw_' + 'a' * 48, jobs_dir=self.jobs_dir, episode_script=Path('/nonexistent'))
        self.assertTrue(did)
        self.assertEqual(len(state['uploaded']), 0)
        self.assertEqual(state['completed']['local_content_hash'], local_hash)

    def test_409_cancel_aborts_without_upload_or_complete(self):
        state = {
            'claimed': False,
            'upload_authorized': True,
            'cancel_on_hb': True,
            'uploaded': bytearray(),
            'heartbeats': [],
            'payload': {'style': 'stage', 'title': '测试片', 'text': '[depot]沈砾：半桶。'},
        }
        url = self._start_server(state)
        did = worker.process_once(url, 'pcw_' + 'a' * 48, jobs_dir=self.jobs_dir, episode_script=self.fake_ep)
        self.assertTrue(did)
        self.assertEqual(len(state['uploaded']), 0)
        self.assertNotIn('completed', state)
        self.assertNotIn('failed', state)
