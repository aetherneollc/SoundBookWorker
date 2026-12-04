import json
import pytest
from render_pixel_story import _load_prop_states


def asset(tmp_path, role, **changes):
    folder = tmp_path / 'props' / 'new_asset'
    folder.mkdir(parents=True)
    data = {'role': role, 'cell': [32, 24], 'foot': [16, 23],
            'states': {'default': {'row': 0, 'frames': 1}}, **changes}
    (folder / 'prop.json').write_text(json.dumps(data), encoding='utf-8')
    (folder / 'sheet.png').write_bytes(b'placeholder')
    return tmp_path


def test_weapon_requires_holdable(tmp_path):
    root = asset(tmp_path, 'weapon')
    with pytest.raises(ValueError, match='must be holdable'):
        _load_prop_states(root, 'new_asset')
    data = json.loads((root / 'props/new_asset/prop.json').read_text())
    data['holdable'] = True
    (root / 'props/new_asset/prop.json').write_text(json.dumps(data))
    assert _load_prop_states(root, 'new_asset') == {'default'}


def test_vehicle_requires_seat_inside_cell(tmp_path):
    root = asset(tmp_path, 'vehicle', seat={'x': 33, 'y': 10}, seat_space='cell')
    with pytest.raises(ValueError, match='seat inside cell'):
        _load_prop_states(root, 'new_asset')
    data = json.loads((root / 'props/new_asset/prop.json').read_text())
    data['seat'] = {'x': 16, 'y': 10}
    (root / 'props/new_asset/prop.json').write_text(json.dumps(data))
    assert _load_prop_states(root, 'new_asset') == {'default'}
