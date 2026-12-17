import unittest,tempfile,queue,json
from pathlib import Path
from unittest.mock import patch
from episode import compile_job
import panel
class Episodes(unittest.TestCase):
    def setUp(self):
        self.raw=dict(style='west',title='回归',text='林遥：西巷十七号。\n[water]沈砾：水出来了！')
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

