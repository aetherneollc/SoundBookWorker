import json
import pytest
from render_pixel_story import _load_scene_v2, validate_stage_v2


def test_road_contract_rejects_outside_horizon(tmp_path):
    folder = tmp_path / 'scenes' / 'road'
    folder.mkdir(parents=True)
    (folder / 'bg.png').write_bytes(b'placeholder')
    scene = {'size': [320, 320], 'road_perspective': {
        'horizon': 310, 'vanishing_x': 160, 'half_near': 122, 'speed': 3, 'bend': 18}}
    (folder / 'scene.json').write_text(json.dumps(scene))
    with pytest.raises(ValueError, match='horizon outside scene'):
        _load_scene_v2(tmp_path, 'road')
    scene['road_perspective']['horizon'] = 120
    (folder / 'scene.json').write_text(json.dumps(scene))
    assert _load_scene_v2(tmp_path, 'road')[0]['road_perspective']['horizon'] == 120


def test_cockpit_forbids_external_kart():
    from make_road_sample import build_road
    path = build_road()
    stage = json.loads(path.read_text(encoding='utf-8'))
    validate_stage_v2(stage, path.parent)
    stage['shots'][0]['props'] = [{'id': 'kart', 'at': [160, 248]}]
    with pytest.raises(ValueError, match='cockpit shot cannot draw external'):
        validate_stage_v2(stage, path.parent)
