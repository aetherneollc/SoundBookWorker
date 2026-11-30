import json
import os
import tempfile
import unittest
import wave
from pathlib import Path

from PIL import Image

from renderer.layer_shots import _skip_cutout
from renderer.life_framing import inspect_life_plate
from renderer.prepare_remotion import ensure_stage_contract, prepare


def _silent_wav(path: Path) -> None:
    with wave.open(str(path), 'wb') as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(8000)
        handle.writeframes(b'\x00\x00' * 80)


class PrepareRemotionTests(unittest.TestCase):
    def test_repairs_old_generic_layout_from_control_room_location(self):
        shot = {
            'scene_title': '确认姿态读数',
            'location': '地球停泊轨道遥测阶段',
            'description': '周岳在控制台前操作平板，重新排列时间戳。',
            'pixel_story': True,
            'cartoon': {
                'world': {'room': 'exterior', 'light': 'day'},
                'actors': [{'name': '林岚', 'action': 'point'}, {'name': '周岳', 'action': 'work'}],
                'action_event': {'kind': 'reach', 'subject': 'character', 'target': 'panel',
                                 'start': .08, 'contact': .52, 'end': .92,
                                 'from_state': 'ready', 'to_state': 'changed'},
                'stage_layout': {
                    'version': 1, 'coordinate_space': {'width': 320, 'height': 180},
                    'dimensions': {'actor_height': 62, 'rover_width': 56, 'rover_height': 38},
                    'floor': {'far_y': 138, 'near_y': 162, 'vanishing_x': .5},
                    'actors': {'林岚': {'x': .2, 'depth': .5, 'surface': 'floor'}},
                    'rover': {'x': .6, 'depth': .5, 'surface': 'floor'},
                    'setpiece': {'id': 'generic', 'depth': .55},
                },
            },
        }

        ensure_stage_contract(shot)

        self.assertEqual(shot['cartoon']['world']['room'], 'interior')
        self.assertEqual(shot['cartoon']['world']['light'], 'lamp')
        self.assertEqual(shot['cartoon']['action_event']['target'], 'tablet')
        self.assertEqual(shot['cartoon']['action_event']['actor_name'], '周岳')

    def test_orbital_cabin_generic_layout_becomes_spacecraft_stage(self):
        shot = {
            'scene_title': '在轨检查', 'location': '月球轨道',
            'description': '阿拓 AT-1 在航天器内部检查星敏感器。', 'pixel_story': True,
            'cartoon': {
                'world': {'room': 'exterior', 'light': 'day'}, 'actors': [],
                'stage_layout': {'setpiece': {'id': 'generic'}},
            },
        }

        ensure_stage_contract(shot)

        self.assertEqual(shot['cartoon']['world']['room'], 'interior')
        self.assertEqual(shot['cartoon']['stage_layout']['setpiece']['id'], 'orbit')

    def test_ground_control_orbit_telemetry_is_not_mistaken_for_spacecraft_view(self):
        shot = {
            'scene_title': '姿态读数', 'location': '地球停泊轨道遥测阶段',
            'description': '林岚在地面控制室主屏幕前按下 HOLD。', 'pixel_story': True,
            'cartoon': {
                'world': {'room': 'exterior', 'light': 'day'}, 'actors': [{'name': '林岚'}],
                'stage_layout': {'setpiece': {'id': 'generic'}},
            },
        }

        ensure_stage_contract(shot)

        self.assertEqual(shot['cartoon']['stage_layout']['setpiece']['id'], 'generic')
        self.assertEqual(shot['cartoon']['world']['room'], 'interior')

    def test_life_manifest_fades_music_marks_stages_and_skips_the_chime(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            image = root / 'life.png'
            image.write_bytes(b'\x89PNG\r\n\x1a\nlife')
            bgm = root / 'bgm.wav'
            bed = root / 'bed.wav'
            fx = root / 'fx.wav'
            for path in (bgm, bed, fx):
                _silent_wav(path)
            manifest = root / 'manifest.json'
            manifest.write_text(json.dumps({
                'version': 1, 'variant': 'life', 'fps': 24,
                'episode_number': 1, 'episode_title': '30岁失业程序员的一生', 'language': 'zh',
                'shots': [
                    {'file': str(image), 'duration': 4, 'life': {'age_label': '0岁', 'stage_index': 0, 'mood': 'warm'}},
                    {'file': str(image), 'duration': 4, 'life': {'age_label': '0岁', 'stage_index': 0, 'mood': 'warm'}},
                    {'file': str(image), 'duration': 5, 'life': {'age_label': '18岁', 'stage_index': 1, 'mood': 'hopeful'}},
                    {'file': str(image), 'duration': 4, 'life': {'age_label': '30岁', 'stage_index': 2, 'mood': 'quiet', 'is_stage_start': False}},
                ],
                'cta_card': {'name': 'Alex', 'tagline': 'Spreadsheet shepherd', 'detail': 'The cells outlasted him.', 'url': 'https://surrender.aetherneo.com/v/demo', 'footnote': 'surrender.aetherneo.com'},
                'audio_tracks': [
                    {'file': str(bgm), 'loop': True, 'volume': 0.35},
                    {'file': str(bed), 'loop': True, 'volume': 0.2, 'fade_in': 0, 'fade_out': 4},
                    {'file': str(fx), 'loop': False, 'volume': 0.8, 'fade_in': -0.4, 'fade_out': 1.25, 'start_ms': 0},
                ],
            }, ensure_ascii=False), encoding='utf-8')
            output = root / 'props.json'
            previous = Path.cwd()
            try:
                os.chdir(root)
                prepare(manifest, output)
                props = json.loads(output.read_text(encoding='utf-8'))
                chime_written = (root / 'media' / 'intro-chime.wav').is_file()
            finally:
                os.chdir(previous)

        self.assertEqual(props['variant'], 'life')
        self.assertEqual(props['ctaFrames'], 204)
        self.assertEqual(props['cta']['name'], 'Alex')
        self.assertEqual(props['cta']['detail'], 'The cells outlasted him.')
        self.assertTrue(str(props['cta']['qr']).endswith('.png'))
        self.assertGreater(props['introFrames'], 0)
        self.assertFalse(chime_written)
        self.assertFalse(any('chime' in item['src'] for item in props['audio']))
        lives = [shot['life'] for shot in props['shots']]
        self.assertEqual([item['is_stage_start'] for item in lives], [True, False, True, False])
        self.assertEqual([item['age_label'] for item in lives], ['0岁', '0岁', '18岁', '30岁'])
        self.assertEqual([item['stage_index'] for item in lives], [0, 0, 1, 2])
        self.assertEqual(lives[0]['mood'], 'warm')
        self.assertEqual(lives[2]['mood'], 'hopeful')
        self.assertTrue(all(str(shot['src']).startswith('media/') for shot in props['shots']))
        music, explicit, effect = props['audio']
        self.assertEqual(music['from'], 0)
        self.assertTrue(music['loop'])
        self.assertEqual(music['volume'], 0.35)
        self.assertEqual(music['fade_in'], 1.5)
        self.assertEqual(music['fade_out'], 2.5)
        self.assertEqual(explicit['fade_in'], 0)
        self.assertEqual(explicit['fade_out'], 4)
        self.assertEqual(explicit['from'], 0)
        self.assertEqual(effect['fade_in'], 0)
        self.assertEqual(effect['fade_out'], 1.25)
        self.assertFalse(effect['loop'])
        self.assertGreater(effect['from'], 0)

    def test_episode_intro_still_gets_a_chime(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            image = root / 'shot.png'
            image.write_bytes(b'\x89PNG\r\n\x1a\nshot')
            manifest = root / 'manifest.json'
            manifest.write_text(json.dumps({
                'version': 1, 'fps': 24, 'episode_title': '轨道遥测', 'language': 'zh',
                'shots': [{'file': str(image), 'duration': 2}],
            }), encoding='utf-8')
            output = root / 'props.json'
            previous = Path.cwd()
            try:
                os.chdir(root)
                prepare(manifest, output)
                props = json.loads(output.read_text(encoding='utf-8'))
                chime = root / 'media' / 'intro-chime.wav'
                chime_exists = chime.is_file()
            finally:
                os.chdir(previous)
        self.assertNotIn('variant', props)
        self.assertTrue(chime_exists)
        self.assertTrue(any('intro-chime' in item['src'] for item in props['audio']))
        self.assertNotIn('fade_in', props['audio'][0])

    def test_life_shots_skip_character_cutout(self):
        self.assertTrue(_skip_cutout({'file': 'a.png', 'life': {'age_label': '30岁', 'stage_index': 2}}))
        self.assertTrue(_skip_cutout({
            'file': 'a.png', 'life': {'age_label': '1岁', 'stage_index': 0},
            'story_motion': {'actors': [{'name': '甲'}]},
        }))
        self.assertFalse(_skip_cutout({'file': 'a.png', 'camera': 'push'}))
        self.assertTrue(_skip_cutout({'file': 'a.png', 'rover': {'action': 'idle'}}))


    def test_life_cut_overlay_survives_and_after_src_is_filled(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            image = root / 'life.png'
            after = root / 'after.png'
            image.write_bytes(b'\x89PNG\r\n\x1a\nlife')
            after.write_bytes(b'\x89PNG\r\n\x1a\nafter')
            manifest = root / 'manifest.json'
            manifest.write_text(json.dumps({
                'version': 1, 'variant': 'life', 'fps': 24,
                'episode_number': 1, 'episode_title': '座位', 'language': 'zh',
                'shots': [
                    {'file': str(image), 'duration': 4, 'life': {
                        'age_label': '', 'stage_index': 0, 'motion': 'cut', 'shot_kind': 'diagram',
                        'disclosure': 'illustrative', 'text_layer': '100 个座位 / 102 份预订',
                        'state_before': 'open', 'state_after': 'booked', 'after_file': str(after),
                    }},
                    {'file': str(image), 'duration': 4, 'life': {
                        'age_label': '18岁', 'stage_index': 1, 'motion': 'state',
                        'after_src': 'media/kept.png', 'after_file': str(after),
                    }},
                ],
            }, ensure_ascii=False), encoding='utf-8')
            output = root / 'props.json'
            previous = Path.cwd()
            try:
                os.chdir(root)
                prepare(manifest, output)
                props = json.loads(output.read_text(encoding='utf-8'))
                after_copied = (root / 'public' / 'media' / 'after.png').is_file()
            finally:
                os.chdir(previous)

        life = props['shots'][0]['life']
        self.assertEqual(life['motion'], 'cut')
        self.assertEqual(life['text_layer'], '100 个座位 / 102 份预订')
        self.assertEqual(life['disclosure'], 'illustrative')
        self.assertEqual(life['age_label'], '')
        self.assertEqual(life['shot_kind'], 'diagram')
        self.assertEqual(life['state_before'], 'open')
        self.assertEqual(life['state_after'], 'booked')
        self.assertEqual(life['after_src'], 'media/after.png')
        self.assertEqual(life['after_file'], str(after))
        self.assertTrue(after_copied)
        kept = props['shots'][1]['life']
        self.assertEqual(kept['after_src'], 'media/kept.png')
        self.assertEqual(kept['age_label'], '18岁')

    def test_life_skip_intro_yields_zero_intro_frames(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            image = root / 'life.png'
            image.write_bytes(b'\x89PNG\r\n\x1a\nlife')
            manifest = root / 'manifest.json'
            manifest.write_text(json.dumps({
                'version': 1, 'variant': 'life', 'fps': 24, 'skip_intro': True,
                'episode_number': 1, 'episode_title': '30岁失业程序员的一生', 'language': 'zh',
                'shots': [
                    {'file': str(image), 'duration': 4, 'life': {'age_label': '0岁', 'stage_index': 0, 'mood': 'warm'}},
                ],
            }, ensure_ascii=False), encoding='utf-8')
            output = root / 'props.json'
            previous = Path.cwd()
            try:
                os.chdir(root)
                prepare(manifest, output)
                props = json.loads(output.read_text(encoding='utf-8'))
            finally:
                os.chdir(previous)

        self.assertEqual(props['variant'], 'life')
        self.assertEqual(props['introFrames'], 0)
        self.assertEqual(props['shots'][0]['from'], 0)
        self.assertEqual(props['shots'][0]['life']['age_label'], '0岁')
        self.assertEqual(props['ctaFrames'], 0)

    def test_portrait_life_aligns_detected_matte_across_both_states(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            before = root / 'before.png'
            after = root / 'after.png'
            with Image.new('RGB', (360, 640)) as plate:
                plate.paste('#ad5334', (30, 205, 330, 435))
                plate.save(before)
            with Image.new('RGBA', (360, 640), (100, 90, 80, 0)) as plate:
                plate.paste('#43af84', (32, 206, 329, 433))
                plate.save(after)

            manifest = root / 'manifest.json'
            manifest.write_text(json.dumps({
                'version': 1, 'variant': 'life', 'width': 1080, 'height': 1920,
                'fromart_export': {'cut': 'short'}, 'skip_intro': True,
                'shots': [{'file': str(before), 'duration': 2, 'life': {
                    'motion': 'state', 'after_file': str(after), 'focus_x': .37, 'framing': 'close',
                }}],
            }), encoding='utf-8')
            output = root / 'props.json'
            previous = Path.cwd()
            try:
                os.chdir(root)
                prepare(manifest, output)
                props = json.loads(output.read_text(encoding='utf-8'))
            finally:
                os.chdir(previous)

        self.assertEqual((props['width'], props['height'], props['lifeCut']), (1080, 1920, 'short'))
        life = props['shots'][0]['life']
        self.assertEqual(life['plate'], life['after_plate'])
        self.assertGreaterEqual(life['plate']['left'], 32)
        self.assertGreaterEqual(life['plate']['top'], 206)
        self.assertLessEqual(life['plate']['right'], 329)
        self.assertLessEqual(life['plate']['bottom'], 433)
        self.assertEqual(life['focus_x'], .37)
        self.assertEqual(life['framing'], 'close')

    def test_dark_scene_with_no_hard_matte_keeps_its_framing(self):
        with tempfile.TemporaryDirectory() as tmp:
            picture = Path(tmp) / 'scene.png'
            with Image.new('RGB', (320, 560)) as plate:
                for x in range(320):
                    shade = min(64, x // 4)
                    plate.paste((shade, shade, shade + 6), (x, 0, x + 1, 560))
                plate.paste('#766958', (4, 180, 48, 280))
                plate.save(picture)
            framing = inspect_life_plate(picture)

        self.assertEqual(framing, dict(width=320, height=560, left=0, top=0, right=320, bottom=560))

    def test_portrait_life_rejects_missing_declared_after_state(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            before = root / 'before.png'
            with Image.new('RGB', (360, 640), '#ad5334') as plate:
                plate.save(before)
            manifest = root / 'manifest.json'
            manifest.write_text(json.dumps({
                'version': 1, 'variant': 'life', 'width': 1080, 'height': 1920,
                'fromart_export': {'cut': 'short'}, 'skip_intro': True,
                'shots': [{'file': str(before), 'duration': 2, 'life': {
                    'motion': 'state', 'after_key': 'missing-after.png',
                }}],
            }), encoding='utf-8')
            previous = Path.cwd()
            try:
                os.chdir(root)
                with self.assertRaisesRegex(ValueError, 'Portrait Life shot 1 has no readable after-state image'):
                    prepare(manifest, root / 'props.json')
            finally:
                os.chdir(previous)


if __name__ == '__main__':
    unittest.main()
