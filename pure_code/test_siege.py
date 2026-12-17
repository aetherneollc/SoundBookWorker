"""No GL, synthesis, model, HTTP listener or encoder."""
import io, json, unittest
from unittest.mock import patch
from siege_plan import ROWS, CUTS
from pack_breakwater import timeline
from episode import compile_job
import scriptwriter


class TestSiege(unittest.TestCase):
    def test_shotlist(self):
        schedule = timeline()
        self.assertEqual(len(schedule), 113)
        self.assertEqual(len(CUTS), 90)
        self.assertEqual(sum(s['dur'] for s in schedule), 600)
        self.assertEqual(
            [s['start'] for s in schedule if s.get('index') == 0],
            [0, 69, 136, 200, 265, 330, 393, 457, 522],
        )
        for s in schedule:
            if 'west' in s:
                self.assertEqual(s['rate'], 1)
                self.assertTrue(0 <= s['west'] < 91)
                self.assertLessEqual(s['west'] + s['rate'] * s['dur'], 91)
            else:
                self.assertTrue(all(.19 < t < s['dur'] for t in s['hits']))

    def test_panel_roundtrip(self):
        text = '\n'.join('[' + r[1] + ']' + (r[2] + '：' + r[3] if r[2] else '') for r in ROWS)
        job = compile_job(dict(style='siege', title='断流', text=text))
        self.assertEqual(job['rows'], ROWS)

    def test_captions_and_model(self):
        custom = compile_job(dict(style='siege', title='断流', text='[cutaa]旁白：西巷断水。\n[cutdc]林遥：顶住！'))
        self.assertEqual([r[2] for r in custom['rows']], ['旁白', '林遥', ''])
        response = {'candidates': [{'content': {'parts': [{'text': json.dumps([
            ['cutaa', '旁白', '西巷断水。'],
            ['cutdc', '林遥', '顶住！'],
            ['water', '守闸人', '水出来了！'],
        ])}]}}]}
        with patch.dict('os.environ', GEMINI_API_KEY='mock', GEMINI_MODEL='test'), \
                patch('urllib.request.urlopen', return_value=io.BytesIO(json.dumps(response).encode())):
            res = scriptwriter.write(dict(style='siege', title='断流', idea='西巷保卫战'))
            self.assertIn('[cutaa]旁白：西巷断水。', res['text'])

    def test_bridge_motion(self):
        from siege_plan import collapse,contact
        self.assertEqual(collapse('crack',1),collapse('drift',0))
        self.assertEqual(collapse('drift',1),(1,8))
        self.assertGreater(contact(-.2,False,.39),contact(-.2,True,.39))
        self.assertEqual(contact(0,False,.39),contact(0,True,.39))

    def test_landing_and_recovery(self):
        from siege_plan import LAND, collapse, recoil, bounce
        self.assertEqual(collapse('drift', LAND), collapse('drift', 1))
        self.assertEqual([bounce(t) for t in (-1, 0, .36, .54, 1)], [0]*5)
        self.assertGreater(bounce(.18), bounce(.45))
        self.assertGreater(bounce(.45), 0)
        self.assertEqual(recoil(-.02), 0)
        self.assertGreater(recoil(.08), 0)
        self.assertLess(recoil(.25), 0)
        self.assertLess(abs(recoil(1.5)), .002)

    def test_retimed_cast_cache(self):
        from siege_plan import shot_cache_state
        shifted = [[ROWS[0][0]+1, *ROWS[0][1:]], *ROWS[1:]]
        for i, row in enumerate(ROWS[1:], 1):
            same = shot_cache_state(ROWS,i) == shot_cache_state(shifted,i)
            self.assertEqual(same, row[1] in CUTS)
