"""Verify minimal binary glTF 2.0 loader and OpenGL crest mesh compilation."""
import struct, unittest
from gltf_mesh import ensure_bridge_crest, load_glb, draw_glb
from raster import o


class TestGltfMesh(unittest.TestCase):
    def test_bridge_crest_glb_loads_cleanly(self):
        glb = ensure_bridge_crest()
        self.assertTrue(glb.is_file())
        raw = glb.read_bytes()
        magic, version, length = struct.unpack_from('<III', raw, 0)
        self.assertEqual(magic, 0x46546C67)
        self.assertEqual(version, 2)
        self.assertEqual(length, len(raw))
        dl = load_glb(str(glb.resolve()))
        self.assertGreater(dl, 0)
        draw_glb(glb, 0, 0, 0, s=0.2, yaw=90)
        self.assertEqual(o.glGetError(), 0)
