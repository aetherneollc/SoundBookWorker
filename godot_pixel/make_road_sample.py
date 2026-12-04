"""Isolated pseudo-3D road preview with a near-camera kart."""
import json
import shutil
from pathlib import Path
from PIL import Image, ImageDraw
from make_weapon_sample import build

def build_road():
    source = build().parent
    target = source.parent / 'road-perspective-sample'
    shutil.copytree(source, target, dirs_exist_ok=True)
    stage_path = target / 'stage.json'
    stage = json.loads(stage_path.read_text(encoding='utf-8'))
    shot = stage['shots'][0]
    shot.update(scene_id='road_demo', scene_state={}, actors=[], events=[],
                props=[{'id': 'kart', 'at': [160, 248], 'state': 'default'}],
                camera={'landscape': {'zoom': 1, 'x': 0, 'y': 90}, 'portrait': {'zoom': 1, 'x': 70, 'y': 0}})
    stage['cast'] = {}
    stage['props'] = {'kart': {'prop_id': 'road_kart_sample'}}
    stage_path.write_text(json.dumps(stage, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    folder = target / 'pixel_library/scenes/road_demo'
    folder.mkdir(parents=True, exist_ok=True)
    scene = {'schema_version': 1, 'scene_id': 'road_demo', 'size': [320, 320],
             'layers': [{'file': 'bg.png', 'z': 'back'}], 'occluders': [], 'states': {}, 'ambient': [],
             'road_perspective': {'horizon': 122, 'vanishing_x': 160, 'half_near': 140, 'bend': 11, 'speed': 3}}
    (folder / 'scene.json').write_text(json.dumps(scene, indent=2) + '\n', encoding='utf-8')
    bg = Image.new('RGBA', (320, 320), '#91aabc')
    draw = ImageDraw.Draw(bg)
    draw.rectangle((0, 88, 319, 319), fill='#6d8176')
    draw.polygon([(0, 117), (28, 80), (58, 113), (90, 77), (125, 119), (191, 119),
                  (236, 72), (268, 117), (300, 91), (319, 120)], fill='#566f70')
    draw.rectangle((0, 120, 319, 319), fill='#3b6253')
    for x in (12, 45, 285, 306):
        draw.rectangle((x, 108, x + 3, 166), fill='#293f3c')
        draw.ellipse((x - 12, 88, x + 15, 126), fill='#285347')
    bg.save(folder / 'bg.png')
    vehicle = target / 'pixel_library/props/road_kart_sample'
    vehicle.mkdir(parents=True, exist_ok=True)
    data = {'schema_version': 1, 'prop_id': 'road_kart_sample', 'role': 'vehicle',
            'cell': [72, 48], 'foot': [36, 45], 'seat': {'x': 36, 'y': 25}, 'seat_space': 'cell',
            'shadow_w': 54, 'states': {'default': {'row': 0, 'frames': 1, 'fps': 1, 'loop': False}}}
    (vehicle / 'prop.json').write_text(json.dumps(data, indent=2) + '\n', encoding='utf-8')
    kart = Image.new('RGBA', (72, 48))
    draw = ImageDraw.Draw(kart)
    draw.ellipse((3, 32, 68, 47), fill='#121c26')
    draw.polygon([(4, 25), (13, 19), (56, 19), (68, 26), (62, 38), (10, 38)], fill='#c65036')
    draw.polygon([(17, 18), (24, 10), (49, 10), (55, 18)], fill='#394e63')
    draw.rectangle((30, 10, 42, 24), fill='#263744')
    draw.rectangle((7, 27, 19, 31), fill='#f2c26d')
    draw.rectangle((53, 27, 65, 31), fill='#f2c26d')
    draw.rectangle((18, 35, 54, 38), fill='#742d32')
    kart.save(vehicle / 'sheet.png')
    return stage_path

if __name__ == '__main__':
    print(build_road())
