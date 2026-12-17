import unittest
import numpy as np
from local_voice import CAST
from sound import fit,R
import json
from pathlib import Path

class TestAudio(unittest.TestCase):
    def test_all_speakers(self):
        for script in ['story','west']:
            rows=json.loads(Path(__file__).with_name(script+'.json').read_text(encoding='utf-8-sig'))
            for row in rows:
                if row[3]:self.assertIn(row[2],CAST)
        self.assertEqual(3,len({CAST[name] for name in ['沈砾','林遥','守闸人']}))
    def test_time_fit_keeps_pitch(self):
        tone=np.sin(2*np.pi*440*np.arange(5*R)/R)
        a=fit(tone,4)
        self.assertLess(len(a),R*3.75)
        peak=np.argmax(abs(np.fft.rfft(a)))*R/len(a)
        self.assertLess(abs(peak-440),2)

