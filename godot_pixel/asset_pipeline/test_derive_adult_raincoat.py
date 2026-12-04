import json
import tempfile
import unittest
from pathlib import Path

from PIL import Image

from derive_adult_raincoat import derive, map_y


class AdultRaincoatTest(unittest.TestCase):
    def test_all_action_anchors_and_original_art_remain_usable(self):
        source = Path(__file__).resolve().parents[1] / "library" / "characters" / "lin_raincoat"
        source_meta = json.loads((source / "character.json").read_text(encoding="utf-8"))
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "adult"
            derive(source, target)
            derived = json.loads((target / "character.json").read_text(encoding="utf-8"))
            original = Image.open(source / "sheet.png")
            sheet = Image.open(target / "sheet.png")
            self.assertEqual(sheet.size, original.size)
            self.assertEqual(derived["foot"], source_meta["foot"])
            self.assertEqual(derived["actions"].keys(), source_meta["actions"].keys())
            self.assertEqual(sheet.getpixel((36, 95))[3] > 0, original.getpixel((36, 95))[3] > 0)
            self.assertEqual(map_y(95), 95)
            for action_name, action in source_meta["actions"].items():
                for view_name, variant in action["directions"].items():
                    replacement = derived["actions"][action_name]["directions"][view_name]
                    self.assertEqual(replacement["row"], variant["row"])
                    for before, after in zip(variant["hand"], replacement["hand"]):
                        self.assertEqual(after[1], map_y(before[1]))


if __name__ == "__main__":
    unittest.main()
