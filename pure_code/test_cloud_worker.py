"""Unit tests for scripts/pure_code_worker.py against a local mock HTTP server."""
import hashlib
import json
import sys
import tempfile
import threading
import unittest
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
