"""Run in a dedicated process so the OpenGL context stays local."""
import unittest
from west import frame,shots,o,c

class TestWest(unittest.TestCase):
    def test_continuity(self):
        clock=0
        depth=c.c_int()
        for i,row in enumerate(shots):
            for progress in (0,.5,.99):
                with self.subTest(shot=row[1],progress=progress):
                    im=frame(clock+row[0]*progress,i,progress)
                    self.assertEqual(im.size,(1280,720))
                    o.glGetIntegerv(2979,c.byref(depth))
                    self.assertEqual(depth.value,1)
                    self.assertEqual(o.glGetError(),0)
                    lo,hi=im.convert('L').getextrema()
                    self.assertGreater(hi-lo,45)
            clock+=row[0]
        self.assertEqual(clock,87)

