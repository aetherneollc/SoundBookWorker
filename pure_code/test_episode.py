import unittest,tempfile,queue,json
from pathlib import Path
from unittest.mock import patch
from episode import compile_job
import panel
class Episodes(unittest.TestCase):
    def setUp(self):
        self.raw=dict(style='west',title='回归',text='林遥：西巷十七号。\n[water]沈砾：水出来了！')
    def test_prop_continuity(self):
        first=panel.preview(dict(style='stage',title='交接',text='[handoff]林遥：给我。'))['final']
        raw=dict(style='stage',title='水',initial=first,text='林遥：第一桶。\n[handoff]老周：给我的？')
        import director
        trace=director.track('stage',compile_job(raw)['rows'],first)
        self.assertEqual(trace[0]['before'],first)
        self.assertEqual(trace[0]['after']['left'],'老周')
        self.assertEqual(trace[1]['after']['owner'],'老周')
        self.assertEqual(trace[-1]['after']['prop'],'bucket')
        self.assertEqual(panel.preview(dict(raw,initial=trace[-1]['after'],text='老周：谢谢。'))['final']['prop'],'bucket')
        with self.assertRaises(ValueError):
            compile_job(dict(raw,initial=dict(first,prop='invalid')))

    def test_auto(self):
        rows=compile_job(self.raw)['rows']
        self.assertEqual([r[1] for r in rows],['number','water','credits'])
        self.assertEqual(compile_job(dict(self.raw,rows=rows))['rows'],rows)
    def test_invalid(self):
        for text in ['[bogus]','小七：来了。','林遥：','']:
            with self.assertRaises(ValueError):compile_job(dict(self.raw,text=text))
    def test_retry(self):
        with tempfile.TemporaryDirectory() as d,patch.object(panel,'ROOT',Path(d)),patch.object(panel,'jobs',queue.Queue()):
            a=panel.enqueue(self.raw)
            self.assertEqual(panel.enqueue(self.raw),a)
            self.assertEqual(panel.jobs.qsize(),1)
            folder=panel.jobs.get()
            panel.status(folder,'failed')
            self.assertEqual(panel.enqueue(self.raw)['stage'],'queued')
            self.assertEqual(panel.jobs.get(),folder)
    def test_scriptwriter(self):
        import scriptwriter,io
        response={'candidates':[{'content':{'parts':[{'text':json.dumps([['number','林遥','到了'],['water','沈砾','出水了']])}]}}]}
        with patch.dict('os.environ',GEMINI_API_KEY='mock',GEMINI_MODEL='test'),patch('urllib.request.urlopen',return_value=io.BytesIO(json.dumps(response).encode())):
            result=scriptwriter.write(dict(self.raw,idea='送水'))
            self.assertIn('[number]',result['text'])

