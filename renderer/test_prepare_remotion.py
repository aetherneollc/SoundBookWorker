import json
import os
import tempfile
import unittest
import wave
from pathlib import Path

import numpy as np
from PIL import Image

from renderer.layer_shots import _skip_cutout
from renderer.life_framing import inspect_life_plate
from renderer.life_plate import cover_life_provider_mark
from renderer.prepare_remotion import ensure_stage_contract, prepare
from renderer.timeline_common import build_voice_locked_timeline, shot_duration_frames


def _silent_wav(path: Path) -> None:
    with wave.open(str(path), 'wb') as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(8000)
        handle.writeframes(b'\x00\x00' * 80)


def _wav(path: Path, seconds: float) -> None:
    rate = 8000
    frames = max(1, int(round(seconds * rate)))
    with wave.open(str(path), 'wb') as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        handle.writeframes(b'\x00\x00' * frames)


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

    def test_long_life_cut_keeps_authored_span_when_tts_is_faster(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            image = root / 'life.png'
            Image.new('RGB', (64, 36), '#8a5a3a').save(image)
            lines = []
            for index, seconds in enumerate((1.2, 1.4, 1.1, 1.3), start=1):
                path = root / f'line-{index}.wav'
                _wav(path, seconds)
                lines.append({
                    'file': str(path), 'scene_number': 1, 'dialogue_number': index,
                    'caption_text': f'Line {index} about Maya Chen at the airport.',
                    'speaker': '旁白', 'start_ms': 0, 'volume': 1,
                })
            manifest = root / 'manifest.json'
            manifest.write_text(json.dumps({
                'version': 1, 'variant': 'life', 'timeline_mode': 'voice_locked',
                'width': 1280, 'height': 720, 'fps': 24, 'skip_intro': True,
                'fromart_export': {'cut': 'long'},
                'episode_title': 'The Life of a Rideshare Driver', 'language': 'en',
                'shots': [
                    {'file': str(image), 'duration': 60.44, 'scene_number': 1, 'life': {'text_layer': 'Maya Chen'}},
                    {'file': str(image), 'duration': 60.44, 'scene_number': 1, 'life': {'text_layer': 'airport'}},
                ],
                'audio_tracks': lines,
            }), encoding='utf-8')
            output = root / 'props.json'
            previous = Path.cwd()
            try:
                os.chdir(root)
                prepare(manifest, output)
                props = json.loads(output.read_text(encoding='utf-8'))
            finally:
                os.chdir(previous)

        self.assertEqual(props['lifeCut'], 'long')
        self.assertEqual(props['introFrames'], 0)
        self.assertEqual(props['ctaFrames'], 0)
        expected_shot = shot_duration_frames(60.44, 24)
        self.assertEqual([shot['duration'] for shot in props['shots']], [expected_shot, expected_shot])
        self.assertEqual(props['durationInFrames'], expected_shot * 2)
        self.assertGreaterEqual(props['durationInFrames'] / 24, 120)
        voices = [item['from'] for item in props['audio']]
        self.assertEqual(voices[0], 0)
        self.assertGreater(voices[-1], expected_shot)
        self.assertLess(voices[-1], props['durationInFrames'])
        self.assertEqual(props['captions'][-1]['text'], 'Line 4 about Maya Chen at the airport.')
        self.assertLess(props['captions'][-1]['to'], props['durationInFrames'])

    def test_long_life_cut_keeps_explicit_line_starts(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            first, second = root / 'a.wav', root / 'b.wav'
            _wav(first, 1.0)
            _wav(second, 1.0)
            shots = [
                {'duration': 30, 'scene_number': 1},
                {'duration': 30, 'scene_number': 1},
            ]
            tracks = [
                {'file': str(first), 'scene_number': 1, 'dialogue_number': 1, 'caption_text': 'Opening.', 'speaker': '旁白', 'start_ms': 0},
                {'file': str(second), 'scene_number': 1, 'dialogue_number': 2, 'caption_text': 'Later.', 'speaker': '旁白', 'start_ms': 40000},
            ]
            _, captions = build_voice_locked_timeline(
                {'timeline_mode': 'voice_locked', 'variant': 'life', 'skip_intro': True},
                shots, tracks, 24, hold_authored_span=True,
            )
        self.assertEqual([shot['duration'] for shot in shots], [30, 30])
        self.assertEqual(tracks[0]['start_ms'], 0)
        self.assertEqual(tracks[1]['start_ms'], 40000)
        self.assertEqual(captions[-1]['text'], 'Later.')
        self.assertEqual(captions[-1]['from'], round(40 * 24))

    def test_long_life_cut_extends_when_measured_speech_runs_past_the_plan(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            voices = []
            for index in range(3):
                path = root / f'line-{index}.wav'
                _wav(path, 4.0)
                voices.append({
                    'file': str(path), 'scene_number': 1, 'dialogue_number': index + 1,
                    'caption_text': f'Sentence {index}.', 'speaker': '旁白', 'start_ms': 0,
                })
            shots = [{'duration': 4, 'scene_number': 1}, {'duration': 4, 'scene_number': 1}]
            build_voice_locked_timeline(
                {'timeline_mode': 'voice_locked', 'skip_intro': True},
                shots, voices, 24, hold_authored_span=True,
            )
        self.assertGreater(sum(shot['duration'] for shot in shots), 12)
        self.assertGreater(voices[-1]['start_ms'], 7000)

    def test_real_corner_word_is_covered_without_touching_the_rest_of_the_plate(self):
        font_path = Path('/usr/share/fonts/truetype/wqy/wqy-microhei.ttc')
        if not font_path.is_file():
            self.skipTest('CJK font is not installed')
        from PIL import ImageDraw, ImageFont
        plate = np.zeros((720, 1280, 3), dtype=np.uint8)
        plate[:, :] = (48, 32, 24)
        plate[400:680, 900:1240] = (110, 72, 48)
        canvas = Image.fromarray(plate, 'RGB')
        ImageDraw.Draw(canvas).text(
            (1160, 684), 'AI生成',
            font=ImageFont.truetype(str(font_path), 22),
            fill=(232, 230, 224),
        )
        stamped = np.array(canvas)
        covered = cover_life_provider_mark(stamped)
        self.assertIsNotNone(covered)
        self.assertIsNone(cover_life_provider_mark(covered))
        self.assertTrue(np.array_equal(covered[:400], stamped[:400]))

    def test_short_life_cut_still_packs_to_measured_speech(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            image = root / 'life.png'
            Image.new('RGB', (64, 96), '#355070').save(image)
            voice = root / 'line.wav'
            _wav(voice, 2.0)
            manifest = root / 'manifest.json'
            manifest.write_text(json.dumps({
                'version': 1, 'variant': 'life', 'timeline_mode': 'voice_locked',
                'width': 1080, 'height': 1920, 'fps': 24, 'skip_intro': True,
                'fromart_export': {'cut': 'short'},
                'shots': [
                    {'file': str(image), 'duration': 30, 'scene_number': 1, 'life': {'text_layer': 'Maya'}},
                    {'file': str(image), 'duration': 30, 'scene_number': 1, 'life': {'text_layer': 'Maya'}},
                ],
                'audio_tracks': [{
                    'file': str(voice), 'scene_number': 1, 'dialogue_number': 1,
                    'caption_text': 'A short line.', 'speaker': '旁白', 'start_ms': 0,
                }],
            }), encoding='utf-8')
            output = root / 'props.json'
            previous = Path.cwd()
            try:
                os.chdir(root)
                prepare(manifest, output)
                props = json.loads(output.read_text(encoding='utf-8'))
            finally:
                os.chdir(previous)
        self.assertEqual(props['lifeCut'], 'short')
        self.assertLess(props['durationInFrames'] / 24, 10)

    def test_voice_lock_without_a_long_life_cut_still_follows_the_audio(self):
        voice = None
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'line.wav'
            _wav(path, 2.0)
            shots = [{'duration': 40, 'scene_number': 1}]
            tracks = [{
                'file': str(path), 'scene_number': 1, 'dialogue_number': 1,
                'caption_text': 'Packed.', 'speaker': '旁白', 'start_ms': 8000,
            }]
            build_voice_locked_timeline(
                {'timeline_mode': 'voice_locked', 'skip_intro': True},
                shots, tracks, 24,
            )
            voice = tracks[0]['start_ms']
            duration = shots[0]['duration']
        self.assertEqual(voice, 0)
        self.assertLess(duration, 5)

    def test_provider_mark_detector_ignores_a_lamp_and_a_broad_highlight(self):
        width, height = 640, 360
        lamp = np.zeros((height, width, 3), dtype=np.uint8)
        lamp[:, :] = (70, 48, 36)
        lamp[height - 40:height - 8, width - 48:width - 12] = (210, 36, 28)
        window = np.zeros((height, width, 3), dtype=np.uint8)
        window[:, :] = (40, 48, 60)
        window[height - 120:height - 4, width - 180:width - 4] = (236, 236, 232)
        self.assertIsNone(cover_life_provider_mark(lamp))
        self.assertIsNone(cover_life_provider_mark(window))
        marked = np.zeros((height, width, 3), dtype=np.uint8)
        marked[:, :] = (90, 58, 42)
        marked[height - 28:height - 16, width - 86:width - 22] = (236, 232, 224)
        covered = cover_life_provider_mark(marked)
        self.assertIsNotNone(covered)
        self.assertFalse(np.array_equal(covered, marked))
        self.assertTrue(np.array_equal(covered[:200], marked[:200]))

    def test_life_plate_publish_covers_a_corner_mark_and_leaves_a_clean_plate(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            marked = root / 'marked.png'
            clean = root / 'clean.png'
            _paint_corner_mark(marked)
            Image.new('RGB', (320, 180), '#6e4b38').save(clean)
            manifest = root / 'manifest.json'
            manifest.write_text(json.dumps({
                'version': 1, 'variant': 'life', 'fps': 24, 'skip_intro': True,
                'width': 1280, 'height': 720, 'fromart_export': {'cut': 'long'},
                'shots': [
                    {'file': str(marked), 'duration': 4, 'life': {'text_layer': 'Maya Chen'}},
                    {'file': str(clean), 'duration': 4, 'life': {'text_layer': 'Maya Chen'}},
                ],
            }), encoding='utf-8')
            output = root / 'props.json'
            previous = Path.cwd()
            try:
                os.chdir(root)
                prepare(manifest, output)
                props = json.loads(output.read_text(encoding='utf-8'))
                published_mark = np.array(Image.open(root / 'public' / props['shots'][0]['src']).convert('RGB'))
                published_clean = np.array(Image.open(root / 'public' / props['shots'][1]['src']).convert('RGB'))
                original_clean = np.array(Image.open(clean).convert('RGB'))
            finally:
                os.chdir(previous)
        self.assertIsNone(cover_life_provider_mark(published_mark))
        self.assertTrue(np.array_equal(published_clean, original_clean))


def _paint_corner_mark(path: Path) -> None:
    """A warm plate with a small light ``AI生成``-style word in the bottom-right."""
    width, height = 640, 360
    image = np.zeros((height, width, 3), dtype=np.uint8)
    image[:, :] = (90, 58, 42)
    image[40:300, 80:520] = (180, 120, 78)
    x, y = width - 86, height - 28
    for index in range(4):
        left = x + index * 16
        image[y:y + 12, left:left + 10] = (236, 232, 224)
    Image.fromarray(image, 'RGB').save(path)


if __name__ == '__main__':
    unittest.main()
