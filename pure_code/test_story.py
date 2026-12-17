import json,io,unittest
from unittest.mock import patch
from main import HERE,load,validate,state
from plan import draft

class StoryTests(unittest.TestCase):
    def test_sequence(self):
        rows=load(HERE/'story.json')
        self.assertEqual(sum(r[0] for r in rows),100)
        self.assertEqual(sum(r[5] for r in rows),3)
        self.assertEqual(state(rows,13,.2)[8],0)
        self.assertEqual(state(rows,16,.2)[8],1)

    def test_bad_input(self):
        for bad in [[],[[]],[[2,'face','','',2,0,0,0,0,'bell']]]:
            with self.assertRaises(ValueError):validate(bad)

    def test_draft(self):
        rows=load(HERE/'story.json')
        data={'candidates':[{'content':{'parts':[{'text':json.dumps(rows)}]}}]}
        with patch('urllib.request.urlopen',return_value=io.BytesIO(json.dumps(data).encode())) as api:
            self.assertEqual(validate(draft('海','gemini-test','dummy')),rows)
            self.assertNotIn('dummy',api.call_args.args[0].full_url)

