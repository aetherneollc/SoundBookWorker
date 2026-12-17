import math
import unittest
from gait import body, foot, knee, path, contacts, STRIDE, LEG, STANCE
from siege_plan import ROWS, shot_cache_state


class GaitTests(unittest.TestCase):
    def test_full_cycle(self):
        for j in range(2001):
            u=j/2000
            phase, hip=body(u*STRIDE)
            lift,z,pitch=foot(phase)
            ky,kz=knee(hip,lift,z)
            self.assertAlmostEqual(math.hypot(hip-ky,kz),LEG)
            self.assertAlmostEqual(math.hypot(ky-lift-.106,kz-z),LEG)
            angle=math.radians(pitch)
            for tip in [-.1785,.0865]:
                self.assertGreaterEqual(.106+lift-.106*math.cos(angle)-tip*math.sin(angle),-1e-8)
            if u<=STANCE:
                self.assertAlmostEqual(z-u*STRIDE,-STANCE*STRIDE/2)
                self.assertEqual(lift,0)

    def test_contact_clock(self):
        for i in (23,24,96):
            for time, side, scale in contacts(ROWS,i):
                self.assertTrue(0<=time<ROWS[i][0])
                dist=path(ROWS,i,time/ROWS[i][0])
                phase,_=body(dist/scale)
                lift,z,pitch=foot(phase+side*.5)
                self.assertAlmostEqual(lift,0)
                self.assertAlmostEqual(z,-STRIDE*STANCE/2)

    def test_retime_and_cut(self):
        for duration in (4,5):
            rows=[[duration,'sprint'],[3,'load']]
            self.assertAlmostEqual(path(rows,0,1),path(rows,1,0))
            self.assertAlmostEqual(path(rows,0,1)/duration,(path(rows,1,1)-path(rows,1,0))/3)
        self.assertNotEqual(shot_cache_state(rows,0),shot_cache_state([rows[0],[4,'load']],0))
