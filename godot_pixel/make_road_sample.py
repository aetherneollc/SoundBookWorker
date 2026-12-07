"""Isolated pseudo-3D road preview with a driver cockpit."""
import json
import shutil
from pathlib import Path
from PIL import Image
from make_weapon_sample import build

def build_road():
    source = build().parent
    target = source.parent / 'road-perspective-sample'
    shutil.copytree(source, target, dirs_exist_ok=True)
    stage_path = target / 'stage.json'
    stage = json.loads(stage_path.read_text(encoding='utf-8'))
    shot = stage['shots'][0]
    shot.update(scene_id='road_demo', scene_state={}, actors=[], events=[],
                props=[],
                camera={'landscape': {'zoom': 1, 'x': 0, 'y': 120}, 'portrait': {'zoom': 1, 'x': 70, 'y': 0}})
    stage['cast'] = {}
    stage['props'] = {}
    shot['end_frame'] = 120
    stage['total_frames'] = 120
    stage_path.write_text(json.dumps(stage, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    folder = target / 'pixel_library/scenes/road_demo'
    folder.mkdir(parents=True, exist_ok=True)
    scene = {'schema_version': 1, 'scene_id': 'road_demo', 'size': [320, 320],
             'layers': [{'file': 'bg.png', 'z': 'back'}], 'occluders': [], 'states': {}, 'ambient': [],
             'road_perspective': {'horizon': 140, 'vanishing_x': 160, 'half_near': 140, 'bend': 11, 'speed': 3, 'yaw_amplitude': 55, 'yaw_rate': 0.06},
             'vehicle_interior': {'yaw_amplitude': 55, 'yaw_rate': 0.06}}
    (folder / 'scene.json').write_text(json.dumps(scene, indent=2) + '\n', encoding='utf-8')
    # The live perspective painter supplies the street; keep the fallback neutral.
    Image.new('RGBA', (320, 320), '#0f1828').save(folder / 'bg.png')
    return stage_path

if __name__ == '__main__':
    print(build_road())
