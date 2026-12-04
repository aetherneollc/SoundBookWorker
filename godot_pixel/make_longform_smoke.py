"""Repeat the approved 30 s sample for a structural 600 s render stress test.

The repeated story is synthetic and makes no narrative quality claim.
"""

import copy
import json
import shutil
from pathlib import Path

from render_pixel_story import validate_stage_v2

ROOT = Path(__file__).resolve().parent
SOURCE = ROOT / 'output/pixel-032-director-cut'
TARGET = ROOT / 'output/longform-600-fresh'


def build():
    TARGET.mkdir(parents=True, exist_ok=True)
    shutil.copytree(SOURCE / 'pixel_library', TARGET / 'pixel_library', dirs_exist_ok=True)
    shutil.copytree(SOURCE / 'audio', TARGET / 'audio', dirs_exist_ok=True)
    stage = json.loads((SOURCE / 'stage.json').read_text(encoding='utf-8'))
    original = copy.deepcopy(stage)
    duration = original['total_frames']
    shots, captions, tracks = [], [], []
    for cycle in range(20):
        shift = cycle * duration
        for template in original['shots']:
            shot = copy.deepcopy(template)
            shot['id'] = f'E{cycle + 1:02}_{shot["id"]}'
            shot['start_frame'] += shift
            shot['end_frame'] += shift
            for actor in shot['actors']:
                for track in actor['tracks']:
                    track['start_frame'] += shift
                    track['end_frame'] += shift
            for event in shot['events']:
                event['frame'] += shift
            shots.append(shot)
        for cue in original.get('captions', []):
            shifted = copy.deepcopy(cue)
            shifted['start_frame'] += shift
            shifted['end_frame'] += shift
            captions.append(shifted)
        for track in original.get('audio_tracks', []):
            shifted = copy.deepcopy(track)
            shifted['start_ms'] += cycle * 30000
            tracks.append(shifted)
    stage.update(shots=shots, captions=captions, audio_tracks=tracks, total_frames=duration * 20)
    stage.pop('asset_lock', None)
    path = TARGET / 'stage.json'
    path.write_text(json.dumps(stage, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    validate_stage_v2(stage, TARGET)
    return path


if __name__ == '__main__':
    print(build())
