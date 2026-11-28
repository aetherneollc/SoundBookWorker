"""Regression tests for M7 profile separation, QC gates, vision, and art direction."""
from __future__ import annotations

import json
import math
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from renderer import prepare_stage3d as p3
from renderer.m7 import art_director
from tools import gen_episode_demo
from tools.m7 import vision_qc
from tools.render_episode3d import qc_exit_code


def _generic_manifest() -> dict:
    beats = [
        {
            'id': 'b1',
            'duration': 2.0,
            'speaker': 'linlan',
            'listener': 'chen',
            'action': 'talk',
            'text': '',
            'focal_length_mm': 50.0,
            'sensor_width_mm': 36.0,
        },
        {
            'id': 'b2',
            'duration': 2.0,
            'speaker': 'chen',
            'listener': 'linlan',
            'action': 'talk',
            'text': '',
        },
    ]
    return {
        'version': 1,
        'mode': 'generic',
        'renderer': 'godot3d',
        'width': 1280,
        'height': 720,
        'fps': 24,
        'scene_type': 'observation_bay',
        'lighting_profile': 'day_bay',
        'enable_cutaways': False,
        'art_profile': 'retro_industrial_scifi',
        'cast': {
            'linlan': {'name': 'Linlan', 'height_m': 1.65, 'start_anchor': 'center_a'},
            'chen': {'name': 'Chen', 'height_m': 1.76, 'start_anchor': 'center_b'},
        },
        'beats': beats,
        'shots': beats,
    }


class ProductionProfileTests(unittest.TestCase):
    def test_baseline_keeps_retro_and_cinematic_uses_physical_lens(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            manifest = root / 'manifest.json'
            baseline_doc = _generic_manifest()
            baseline_doc['production_profile'] = 'baseline'
            manifest.write_text(json.dumps(baseline_doc), encoding='utf-8')
            baseline = p3.prepare(manifest, root / 'baseline.json', check_files=False)
            self.assertIn('art_profile', baseline)
            self.assertNotIn('production_profile', baseline)
            self.assertEqual((baseline['width'], baseline['height']), (1280, 720))

            cinematic_doc = _generic_manifest()
            cinematic_doc.update({
                'production_profile': 'cinematic',
                'render_tier': 'HIGH',
                'style_bible': {'template_id': 'cinematic_scifi'},
                'camera_sensor_width_mm': 36.0,
            })
            manifest.write_text(json.dumps(cinematic_doc), encoding='utf-8')
            cinematic = p3.prepare(manifest, root / 'cinematic.json', check_files=False)
            self.assertEqual(cinematic['production_profile'], 'cinematic')
            self.assertNotIn('art_profile', cinematic)
            self.assertEqual((cinematic['width'], cinematic['height']), (1920, 1080))
            self.assertEqual(cinematic['style_bible'], {'template_id': 'cinematic_scifi'})
            shot = next(item for item in cinematic['shots'] if item.get('beat_id') == 'b1')
            expected = math.degrees(2 * math.atan((36.0 * 1080 / 1920) / (2 * 50.0)))
            self.assertEqual(shot['focal_length_mm'], 50.0)
            self.assertAlmostEqual(shot['cameras'][0]['fov'], expected, places=5)


class FailGateTests(unittest.TestCase):
    def test_report_fail_blocks_join_even_when_renderer_returns_zero(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            paths = []
            for name in ('act1', 'act2'):
                folder = root / name
                folder.mkdir()
                manifest = folder / 'manifest.json'
                manifest.write_text('{}', encoding='utf-8')
                paths.append(manifest)

            def fake_run(command, **_kwargs):
                folder = Path(command[command.index('--out-dir') + 1])
                name = Path(command[command.index('--video-name') + 1]).name
                (folder / name).write_bytes(b'video')
                failed = folder.name == 'act1'
                report = {
                    'status': 'FAIL' if failed else 'PASS',
                    'checks': [{
                        'id': 'grounding',
                        'status': 'FAIL',
                        'issues': [{'message': 'feet float'}],
                    }] if failed else [],
                }
                (folder / 'qc_report.json').write_text(json.dumps(report), encoding='utf-8')
                return subprocess.CompletedProcess(command, 0)

            with (
                patch.object(gen_episode_demo.subprocess, 'run', side_effect=fake_run),
                patch.object(gen_episode_demo, 'join_acts') as join,
            ):
                with self.assertRaises(SystemExit) as caught:
                    gen_episode_demo.render_and_join(paths, root)
            self.assertIn('act1', str(caught.exception))
            self.assertIn('feet float', str(caught.exception))
            join.assert_not_called()

    def test_render_exit_mapping_never_accepts_fail(self) -> None:
        self.assertEqual(qc_exit_code({'status': 'FAIL'}, 0), 1)
        self.assertEqual(qc_exit_code({'status': 'WARN'}, 0), 2)
        self.assertEqual(qc_exit_code({'status': 'PASS'}, 0), 0)
        self.assertEqual(qc_exit_code(None, 0), 1)


class VisionRubricTests(unittest.TestCase):
    def test_rubric_pass_and_dimension_floor(self) -> None:
        passed = vision_qc.score_artistic_review(dict(vision_qc.ARTISTIC_RUBRIC))
        self.assertEqual(passed['total_score'], 100)
        self.assertTrue(passed['passed'])

        scores = dict(vision_qc.ARTISTIC_RUBRIC)
        scores['character_design'] = 8.0
        failed = vision_qc.score_artistic_review(scores)
        self.assertGreaterEqual(failed['total_score'], 85)
        self.assertFalse(failed['passed'])
        self.assertIn('character_design', failed['failed_dimensions'])
        self.assertIn('character_ugly', failed['defect_tags'])

    def test_defect_tag_mapping(self) -> None:
        scores = dict(vision_qc.ARTISTIC_RUBRIC)
        scores['set_design'] = 5
        scores['lighting'] = 5
        result = vision_qc.score_artistic_review(scores)
        self.assertIn('set_empty', result['defect_tags'])
        self.assertIn('lighting_fail', result['defect_tags'])

    def test_missing_key_never_returns_pass(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            frame = Path(tmp) / 'frame.png'
            frame.write_bytes(b'nonempty structural frame')
            client = vision_qc.VLMClient(api_keys=[], skip_throttle=True)
            result = vision_qc.artistic_frame_review([frame], client=client)
        self.assertEqual(result['status'], 'UNAVAILABLE')
        self.assertFalse(result['passed'])


class ArtDirectorTests(unittest.TestCase):
    def test_builtin_template_validates_and_generation_is_deterministic(self) -> None:
        for tid in ('cinematic_scifi', 'cinematic_faceted', 'stylized_urban', 'cel_shaded', 'stylized_historical'):
            template = art_director.load_style_template(tid)
            self.assertTrue(art_director.validate_style_bible(template))
            self.assertEqual(len(template['material_rules']), 10)
        first = art_director.generate_style_bible('A damaged moon station.', 'science_fiction')
        second = art_director.generate_style_bible('A damaged moon station.', 'science_fiction')
        self.assertEqual(first, second)
        self.assertEqual(first, art_director.load_style_template('cinematic_scifi'))

    def test_invalid_material_set_is_rejected_and_palette_resolves(self) -> None:
        template = art_director.load_style_template()
        broken = json.loads(json.dumps(template))
        broken['material_rules'].pop('skin')
        with self.assertRaises(art_director.StyleBibleValidationError):
            art_director.validate_style_bible(broken)
        palette = art_director.resolve_palette_for_godot(template)
        self.assertEqual(len(palette['primary']), 4)
        self.assertTrue(all(0.0 <= value <= 1.0 for value in palette['primary']))


if __name__ == '__main__':
    unittest.main()
