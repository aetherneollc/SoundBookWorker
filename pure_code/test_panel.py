"""No listener, remote requests, GL, TTS engine or video process."""
import unittest, tempfile, queue, os, io, json, socket, urllib.error, http.client
from pathlib import Path
from unittest.mock import patch
import panel
import scriptwriter
from reuse import build,seal,good

class PanelTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        for x in (patch.object(panel,'ROOT',self.root),patch.object(panel,'jobs',queue.Queue())):
            x.start()
            self.addCleanup(x.stop)
        self.data=dict(title='测试',style='stage',text='[depot]沈砾：交接。\n[handoff]林遥：给我。')
    def test_no_render(self):
        report=panel.preview(self.data)
        self.assertEqual(report['final']['owner'],'林遥')
        self.assertFalse(list(self.root.iterdir()))
    def test_long_handoff(self):
        data=dict(self.data,text='[handoff]沈砾：'+'字'*52)
        self.assertEqual([r['camera'] for r in panel.preview(data)['shots']],['handoff','talk','talk','credits'])
    def test_templates(self):
        for key in ['west','sea']:
            text='\n'.join('['+r[1]+']'+(r[2]+'：'+r[3] if r[2] else '') for r in panel.TEMPLATES[key])
            self.assertEqual(panel.preview(dict(self.data,text=text,style=key))['count'],len(panel.TEMPLATES[key]))
    def test_range(self):
        for value,expected in [('bytes=0-0',(0,0)),('bytes=-10',(90,99)),('bytes=25-',(25,99)),('bytes=9-900',(9,99))]:
            self.assertEqual(panel.byte_range(value,100),expected)
        for value in ['bytes=-','bytes=110-','bytes=-0','bytes=5-1','bytes=2-4,5-7']:
            with self.assertRaises(ValueError):panel.byte_range(value,100)
    def test_stale(self):
        panel.enqueue(self.data)
        d=panel.jobs.get()
        panel.status(d,'running')
        panel.recover()
        self.assertTrue(panel.jobs.empty())
        self.assertEqual(panel.listing()[0]['stage'],'failed')
    def test_bad_input_on_restart(self):
        panel.enqueue(self.data)
        d=panel.jobs.get()
        (d/'input.json').write_bytes(b'{')
        with self.assertLogs(level='ERROR'):
            panel.recover()
        self.assertTrue(panel.jobs.empty())
        self.assertEqual(panel.listing()[0]['stage'],'failed')
    def test_queued(self):
        panel.enqueue(self.data)
        d=panel.jobs.get()
        with patch.dict(os.environ,MOSS_CACHE_ONLY='0'):panel.recover()
        self.assertEqual(panel.jobs.get_nowait(),d)
    def test_history(self):
        panel.enqueue(self.data)
        d=panel.jobs.get()
        panel.status(d,'done')
        self.assertEqual(panel.listing()[0]['stage'],'failed')
        (d/'state.json').write_bytes(b'{')
        self.assertEqual(panel.listing()[0]['files'],[])
    def test_parent(self):
        job=panel.enqueue(self.data)
        d=panel.jobs.get()
        panel.put(d/'continuity.json',[dict(after=panel.preview(self.data)['final'])])
        nxt=dict(self.data,text='[clinic]林遥：到了。',continue_from=job['id'])
        with self.assertRaises(ValueError):panel.preview(nxt)
        (d/'film.mp4').write_bytes(b'mock')
        panel.status(d,'done')
        self.assertEqual(panel.preview(nxt)['final']['owner'],'林遥')
    def test_cache(self):
        with patch('reuse.HERE',self.root):
            v=build()
            (self.root/'panel.py').write_bytes(b'ui')
            self.assertEqual(build(),v)
            (self.root/'faces.py').write_bytes(b'actor')
            self.assertNotEqual(build(),v)
        f=self.root/'test.mp4'
        f.write_bytes(b'abc')
        seal(f)
        self.assertTrue(good(f))
        f.write_bytes(b'bad')
        self.assertFalse(good(f))
    def test_diagnose_and_lock(self):
        diag=panel.diagnose()
        for key in ('moss_ready','ffmpeg_ready','font_ready','cache_only','gemini','build','jobs_dir','warnings'):
            self.assertIn(key,diag)
        lock1=panel.acquire_instance_lock(19999,lock_dir=self.root)
        self.addCleanup(lock1.close)
        with self.assertRaises(RuntimeError):
            panel.acquire_instance_lock(19999,lock_dir=self.root)
    def test_dedup_and_cancel(self):
        first=panel.enqueue(self.data)
        second=panel.enqueue(self.data)
        self.assertEqual(first['id'],second['id'])
        self.assertEqual(panel.jobs.qsize(),1)
        cancelled=panel.cancel_job(first['id'])
        self.assertEqual(cancelled['stage'],'cancelled')
        with self.assertRaises(ValueError):
            panel.cancel_job(first['id'])
        requeued=panel.enqueue(self.data)
        self.assertEqual(requeued['stage'],'queued')
        class DummyProc:
            killed=False
            def kill(self):self.killed=True
        proc=DummyProc()
        panel.status(self.root/first['id'],'running','1/3')
        with panel.lock:
            panel.active_job.update(id=first['id'],proc=proc)
        try:
            res=panel.cancel_job(first['id'])
            self.assertEqual(res['stage'],'cancelled')
            self.assertTrue(proc.killed)
        finally:
            with panel.lock:
                panel.active_job.update(id=None,proc=None)
    def test_legacy_readonly_hint(self):
        legacy_id='b'*24
        d=self.root/legacy_id
        d.mkdir()
        job=panel.prepare(self.data)
        panel.put(d/'input.json',job)
        panel.put(d/'state.json',dict(id=legacy_id,title='旧任务',stage='done',time=1.0))
        (d/'film.mp4').write_bytes(b'old')
        state=panel.describe(d)
        self.assertTrue(state.get('legacy'))
        self.assertIn('只读兼容',state.get('readonly_hint',''))
    def test_http_origin_and_cancel_route(self):
        from http.server import ThreadingHTTPServer
        import threading
        srv=ThreadingHTTPServer(('127.0.0.1',0),panel.Handler)
        port=srv.server_address[1]
        t=threading.Thread(target=srv.serve_forever,daemon=True)
        t.start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        body=json.dumps(self.data).encode()
        conn=http.client.HTTPConnection('127.0.0.1',port,timeout=5)
        conn.request('POST','/jobs',body,{'Host':f'127.0.0.1:{port}','Origin':'https://evil.example','Content-Type':'application/json'})
        self.assertEqual(conn.getresponse().status,403)
        conn.close()
        conn=http.client.HTTPConnection('127.0.0.1',port,timeout=5)
        conn.request('POST','/jobs',body,{'Host':f'127.0.0.1:{port}','Origin':f'http://127.0.0.1:{port}','Content-Type':'application/json'})
        resp=conn.getresponse()
        self.assertEqual(resp.status,202)
        job=json.loads(resp.read())
        conn.close()
        conn=http.client.HTTPConnection('127.0.0.1',port,timeout=5)
        conn.request('POST',f"/jobs/{job['id']}/cancel",b'{}',{'Host':f'127.0.0.1:{port}','Origin':f'http://127.0.0.1:{port}','Content-Type':'application/json'})
        resp=conn.getresponse()
        self.assertEqual(resp.status,200)
        self.assertEqual(json.loads(resp.read())['stage'],'cancelled')
        conn.close()
    def test_scriptwriter_errors(self):
        payload=dict(style='stage',title='测试',idea='林遥与沈砾交接滤芯')
        with patch.dict(os.environ,GEMINI_API_KEY='k',GEMINI_MODEL='gemini-2.5-flash'):
            with patch('urllib.request.urlopen',side_effect=urllib.error.HTTPError('u',429,'rate',{},None)):
                with self.assertRaisesRegex(ValueError,'限流'):scriptwriter.write(payload)
            with patch('urllib.request.urlopen',side_effect=urllib.error.HTTPError('u',404,'missing',{},None)):
                with self.assertRaisesRegex(ValueError,'模型不可用'):scriptwriter.write(payload)
            with patch('urllib.request.urlopen',side_effect=socket.timeout('timed out')):
                with self.assertRaisesRegex(ValueError,'超时'):scriptwriter.write(payload)
            bad_json=json.dumps({'candidates':[{'content':{'parts':[{'text':'{not json'}]}}]}).encode()
            with patch('urllib.request.urlopen',return_value=io.BytesIO(bad_json)):
                with self.assertRaisesRegex(ValueError,'JSON'):scriptwriter.write(payload)
            bad_action=json.dumps({'candidates':[{'content':{'parts':[{'text':json.dumps([['fly','沈砾','飞起来'],['talk','林遥','好']])}]}}]}).encode()
            with patch('urllib.request.urlopen',return_value=io.BytesIO(bad_action)):
                with self.assertRaisesRegex(ValueError,'超出场景能力'):scriptwriter.write(payload)

