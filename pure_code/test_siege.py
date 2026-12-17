"""No GL, synthesis, model, HTTP listener or encoder."""
import unittest
from siege_plan import ROWS, CUTS
from pack_breakwater import timeline
from episode import compile_job
from scriptwriter import write

class TestSiege(unittest.TestCase):
    def test_shotlist(self):
        schedule=timeline()
        self.assertEqual(len(schedule),113)
        self.assertEqual(len(CUTS),90)
        self.assertEqual(sum(s['dur'] for s in schedule),600)
        self.assertEqual([s['start'] for s in schedule if s.get('index')==0],
                         [0,69,136,200,265,330,393,457,522])
        for s in schedule:
            if 'west' in s:
                self.assertTrue(0<=s['west']<87)
                self.assertLessEqual(s['west']+s['rate']*s['dur'],87)
            else:
                self.assertTrue(all(.19<t<s['dur'] for t in s['hits']))

    def test_panel_roundtrip(self):
        text='\n'.join('['+r[1]+']'+(r[2]+'：'+r[3] if r[2] else '') for r in ROWS)
        job=compile_job(dict(style='siege',title='断流',text=text))
        self.assertEqual(job['rows'],ROWS)

    def test_captions_and_model(self):
        with self.assertRaisesRegex(ValueError,'战况'):
            compile_job(dict(style='siege',title='断流',text='[cutaa]林遥：来了。'))
        with self.assertRaisesRegex(ValueError,'未调用'):
            write(dict(style='siege',idea='任意'))
