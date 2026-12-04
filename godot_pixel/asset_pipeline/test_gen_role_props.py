import json
import sys
from pathlib import Path
from PIL import Image, ImageDraw

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from gen_props import generate_role_asset
from render_pixel_story import _load_prop_states


def test_role_assets_match_renderer_contract_with_mock_provider(tmp_path):
    prompts = []

    def fake_provider(prompt, size):
        prompts.append(prompt)
        image = Image.new('RGBA', size)
        ImageDraw.Draw(image).rectangle((2, 2, size[0] - 3, size[1] - 2), fill='#c65036')
        return image

    weapon = generate_role_asset(tmp_path, 'laser_rifle', 'weapon', 'short sci-fi rifle',
                                 fake_provider, cell=(32, 16))
    vehicle = generate_role_asset(tmp_path, 'red_kart', 'vehicle', 'red racing kart',
                                  fake_provider, cell=(72, 48), seat=(36, 25))
    assert 'grip visible' in prompts[0]
    assert 'three-quarter rear view' in prompts[1]
    assert _load_prop_states(tmp_path, weapon.name) == {'default'}
    assert _load_prop_states(tmp_path, vehicle.name) == {'default'}
    assert json.loads((vehicle / 'prop.json').read_text())['seat_space'] == 'cell'
