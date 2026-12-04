"""Create a deterministic held-prop integration sample from the rain-night stage."""

import copy
import json
import shutil
from pathlib import Path
from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent
SOURCE = ROOT / 'output/pixel-032-director-cut'
TARGET = ROOT / 'output/weapon-contract-sample'


def build():
    TARGET.mkdir(parents=True, exist_ok=True)
    stage = json.loads((SOURCE / 'stage.json').read_text(encoding='utf-8'))
    sample = copy.deepcopy(stage)
    sample['shots'] = [copy.deepcopy(stage['shots'][4])]
    shot = sample['shots'][0]
    offset = shot['start_frame']
    shot['start_frame'] = 0
    shot['end_frame'] -= offset
    for actor in shot['actors']:
        for track in actor['tracks']:
            track['start_frame'] -= offset
            track['end_frame'] -= offset
    for event in shot['events']:
        event['frame'] -= offset
    shot['props'] = [{'id': 'sidearm', 'holder': 'lin', 'state': 'default'}]
    sample['total_frames'] = shot['end_frame']
    sample['props'] = {'sidearm': {'prop_id': 'sidearm_sample'}}
    sample['captions'] = []
    sample['audio_tracks'] = []
    sample.pop('asset_lock', None)
    shutil.copytree(SOURCE / 'pixel_library', TARGET / 'pixel_library', dirs_exist_ok=True)
    folder = TARGET / 'pixel_library/props/sidearm_sample'
    folder.mkdir(parents=True, exist_ok=True)
    data = {'schema_version': 1, 'prop_id': 'sidearm_sample', 'role': 'weapon',
            'cell': [20, 12], 'foot': [2, 9], 'holdable': True,
            'states': {'default': {'row': 0, 'frames': 1, 'fps': 1, 'loop': False}}}
    (folder / 'prop.json').write_text(json.dumps(data, indent=2) + '\n', encoding='utf-8')
    sprite = Image.new('RGBA', (20, 12))
    draw = ImageDraw.Draw(sprite)
    draw.rectangle((2, 4, 16, 7), fill='#39434a')
    draw.rectangle((12, 3, 18, 4), fill='#697883')
    draw.rectangle((5, 8, 8, 11), fill='#283237')
    draw.rectangle((2, 4, 4, 6), fill='#a1afb4')
    sprite.save(folder / 'sheet.png')
    (TARGET / 'stage.json').write_text(json.dumps(sample, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    return TARGET / 'stage.json'


if __name__ == '__main__':
    print(build())
