"""Measure cinematic shot coverage before committing to a long pixel episode."""

import argparse
import json
from pathlib import Path


def audit(stage):
    fps = stage['fps']
    shots = stage['shots']
    issues = []
    last = None
    camera_keys = set()
    for shot in shots:
        sid = shot['id']
        duration = (shot['end_frame'] - shot['start_frame']) / fps
        camera = shot['camera']['landscape']
        key = (camera['zoom'], camera['x'], camera['y'])
        camera_keys.add(key)
        if duration > 12:
            issues.append({'shot': sid, 'code': 'long_hold', 'seconds': round(duration, 2)})
        if duration < 0.5:
            issues.append({'shot': sid, 'code': 'flash_cut', 'seconds': round(duration, 2)})
        if key == last:
            issues.append({'shot': sid, 'code': 'same_camera_consecutive'})
        if duration > 4 and not shot.get('actors') and not shot.get('props') and not shot.get('events'):
            issues.append({'shot': sid, 'code': 'empty_beat'})
        last = key
    runtime = stage['total_frames'] / fps
    return {'seconds': runtime, 'shots': len(shots), 'cuts_per_minute': round(len(shots) * 60 / runtime, 2),
            'unique_landscape_cameras': len(camera_keys), 'issues': issues}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('stage', type=Path)
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    report = audit(json.loads(args.stage.read_text(encoding='utf-8')))
    data = json.dumps(report, ensure_ascii=False, indent=2) + '\n'
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(data, encoding='utf-8')
    else:
        print(data)
