import unittest

from renderer.render import subtitle_chunks


class SubtitleChunkTests(unittest.TestCase):
    def test_apostrophe_stays_inside_the_word(self):
        self.assertEqual(subtitle_chunks("don't stop now", 'narrator'), ["don't stop now"])


if __name__ == '__main__':
    unittest.main()
