import json
import os
import subprocess
import sys
import tempfile
import unittest
import wave
from pathlib import Path

from renderer.render import media_duration, subtitle_chunks
from renderer.synthesize import align_caption_tokens
from renderer.timeline_common import (
    MAX_LIFE_VOICE_GAP,
    VOICE_TAIL,
    build_voice_locked_timeline,
    expand_life_virtual_shots,
    frame,
    inter_voice_gaps,
    life_cta_seconds,
    life_tiktok_pacing_issues,
    repeated_state_switches,
    virtual_camera_signature,
)


def _wav(path: Path, seconds: float) -> None:
    rate = 8000
    frames = max(1, int(round(seconds * rate)))
    with wave.open(str(path), 'wb') as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        handle.writeframes(b'\x00\x00' * frames)


def _voices(root: Path, seconds: list[float], *, starts: list[int] | None = None, scene: int = 1) -> list[dict]:
    tracks = []
    for index, length in enumerate(seconds, start=1):
        path = root / f's{scene}-line-{index}.wav'
        _wav(path, length)
        tracks.append({
            'file': str(path), 'scene_number': scene, 'dialogue_number': index,
            'caption_text': f'Scene {scene} line {index}.', 'speaker': '旁白',
            'start_ms': 0 if starts is None else starts[index - 1],
        })
    return tracks


class TimelineCommonTests(unittest.TestCase):
    def test_gap_cap_shrinks_a_short_read_and_keeps_pauses_under_the_limit(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            shots = [
                {'duration': 60, 'scene_number': 1, 'file': 'a.png', 'life': {'motion': 'hold'}},
                {'duration': 60, 'scene_number': 1, 'file': 'a.png', 'life': {'motion': 'hold'}},
            ]
            tracks = _voices(root, [1.2, 1.4, 1.1, 1.3])
            build_voice_locked_timeline(
                {'timeline_mode': 'voice_locked', 'variant': 'life', 'skip_intro': True},
                shots, tracks, 24, hold_authored_span=True, max_voice_gap=MAX_LIFE_VOICE_GAP,
            )
        gaps = inter_voice_gaps(tracks)
        self.assertTrue(gaps)
        self.assertTrue(all(gap <= MAX_LIFE_VOICE_GAP + 1e-6 for gap in gaps), gaps)
        self.assertLess(sum(shot['duration'] for shot in shots), 10)
        self.assertGreater(sum(shot['duration'] for shot in shots), 5)
        self.assertTrue(all(shot['duration'] < 8 for shot in shots))

    def test_hold_without_a_gap_cap_still_keeps_the_authored_span(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            shots = [{'duration': 60, 'scene_number': 1}, {'duration': 60, 'scene_number': 1}]
            tracks = _voices(root, [1.0, 1.0])
            build_voice_locked_timeline(
                {'timeline_mode': 'voice_locked', 'skip_intro': True},
                shots, tracks, 24, hold_authored_span=True,
            )
        self.assertEqual([shot['duration'] for shot in shots], [60, 60])
        self.assertGreater(tracks[1]['start_ms'], 10000)

    def test_scheduled_pause_over_the_cap_is_pulled_forward(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            shots = [{'duration': 30, 'scene_number': 1}, {'duration': 30, 'scene_number': 1}]
            tracks = _voices(root, [1.0, 1.0], starts=[0, 40000])
            build_voice_locked_timeline(
                {'timeline_mode': 'voice_locked', 'skip_intro': True},
                shots, tracks, 24, hold_authored_span=True, max_voice_gap=MAX_LIFE_VOICE_GAP,
            )
        self.assertEqual(tracks[0]['start_ms'], 0)
        self.assertEqual(tracks[1]['start_ms'], 1600)
        self.assertLess(sum(shot['duration'] for shot in shots), 5)
        self.assertTrue(all(gap <= MAX_LIFE_VOICE_GAP + 1e-6 for gap in inter_voice_gaps(tracks)))

    def test_scheduled_pause_inside_the_cap_stays_put(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            shots = [{'duration': 30, 'scene_number': 1}, {'duration': 30, 'scene_number': 1}]
            tracks = _voices(root, [1.0, 1.0], starts=[0, 1400])
            build_voice_locked_timeline(
                {'timeline_mode': 'voice_locked', 'skip_intro': True},
                shots, tracks, 24, hold_authored_span=True, max_voice_gap=MAX_LIFE_VOICE_GAP,
            )
        self.assertEqual(tracks[1]['start_ms'], 1400)
        self.assertLess(max(inter_voice_gaps(tracks)), 0.5)

    def test_gap_cap_still_extends_when_the_read_runs_past_the_plan(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            shots = [{'duration': 4, 'scene_number': 1}, {'duration': 4, 'scene_number': 1}]
            tracks = _voices(root, [4.0, 4.0, 4.0])
            build_voice_locked_timeline(
                {'timeline_mode': 'voice_locked', 'skip_intro': True},
                shots, tracks, 24, hold_authored_span=True, max_voice_gap=MAX_LIFE_VOICE_GAP,
            )
        self.assertGreater(sum(shot['duration'] for shot in shots), 12)
        self.assertTrue(all(gap <= MAX_LIFE_VOICE_GAP for gap in inter_voice_gaps(tracks)))

    def test_scene_tail_does_not_stack_into_a_long_pause(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            shots = [
                {'duration': 30, 'scene_number': 1},
                {'duration': 30, 'scene_number': 2},
            ]
            tracks = _voices(root, [1.0], scene=1) + _voices(root, [1.0], scene=2)
            build_voice_locked_timeline(
                {'timeline_mode': 'voice_locked', 'skip_intro': True},
                shots, tracks, 24, hold_authored_span=True, max_voice_gap=MAX_LIFE_VOICE_GAP,
            )
        gaps = inter_voice_gaps(tracks)
        self.assertEqual(len(gaps), 1)
        self.assertLessEqual(gaps[0], 0.8)
        self.assertGreater(gaps[0], 0.2)

    def test_virtual_camera_splits_a_long_still_and_a_long_state_once(self):
        for state_seconds in (9, 12):
            with self.subTest(state_seconds=state_seconds):
                still = {
                    'file': 'plate.png', 'key': 'plate', 'duration': 8, 'scene_number': 1,
                    'life': {'motion': 'hold', 'focus_x': 0.4, 'text_layer': 'Maya'},
                }
                state = {
                    'file': 'plate.png', 'key': 'state', 'duration': state_seconds, 'scene_number': 1,
                    'life': {
                        'motion': 'state', 'after_file': 'after.png', 'after_key': 'after',
                        'change_at': 0.4, 'state_before': 'open', 'state_after': 'booked',
                        'focus_x': 0.37, 'framing': 'close',
                    },
                }
                pieces = expand_life_virtual_shots([still, state])
                virtual = [shot for shot in pieces if shot.get('key') == 'plate']
                kept = [shot for shot in pieces if shot['life'].get('motion') == 'state']
                follow = [shot for shot in pieces if shot.get('key') == 'after']
                self.assertGreaterEqual(len(virtual), 3)
                self.assertEqual(len(kept), 1)
                self.assertGreaterEqual(len(follow), 2)
                self.assertEqual(kept[0]['life']['change_at'], 0.4)
                self.assertEqual(kept[0]['life']['after_file'], 'after.png')
                self.assertEqual(kept[0]['life']['state_before'], 'open')
                self.assertEqual(kept[0]['life']['state_after'], 'booked')
                self.assertLessEqual(kept[0]['duration'], 3)
                self.assertEqual(state['duration'], state_seconds)
                self.assertEqual(state['life']['motion'], 'state')
                self.assertEqual(still['life']['motion'], 'hold')
                self.assertEqual(virtual[0]['duration'], 1.0)
                self.assertEqual([shot['life']['motion'] for shot in virtual[:3]], ['establishing', 'push', 'punch'])
                self.assertEqual([shot['life']['virtual_phase'] for shot in virtual[:3]], ['establishing', 'push', 'punch'])
                self.assertTrue(all(shot['file'] == 'plate.png' and shot['key'] == 'plate' for shot in virtual))
                self.assertTrue(all(1.2 <= shot['duration'] <= 3.0 for shot in virtual[1:]))
                self.assertTrue(all(shot['file'] == 'after.png' and shot['key'] == 'after' for shot in follow))
                self.assertTrue(all(shot['duration'] <= 3 for shot in follow))
                self.assertTrue(all(
                    shot['life'].get('motion') != 'state'
                    and 'change_at' not in shot['life']
                    and 'after_file' not in shot['life']
                    and 'after_src' not in shot['life']
                    and 'state_before' not in shot['life']
                    for shot in follow
                ))
                self.assertTrue(all(shot['life'].get('virtual_camera') for shot in follow))
                self.assertAlmostEqual(sum(shot['duration'] for shot in pieces), 8 + state_seconds, places=6)
                self.assertTrue(all(shot['duration'] <= 3 for shot in pieces))
                signatures = [virtual_camera_signature(shot) for shot in virtual + follow]
                self.assertEqual(len(signatures), len(set(signatures)))
                self.assertEqual(repeated_state_switches(pieces), [])
                self.assertEqual(life_tiktok_pacing_issues(pieces), [])

    def test_text_state_card_switches_once_when_there_is_no_after_plate(self):
        card = {
            'file': 'plate.png', 'key': 'card', 'duration': 10, 'scene_number': 1,
            'life': {
                'motion': 'state', 'change_at': 0.35, 'text_layer': 'Maya',
                'state_before': 'open', 'state_after': 'booked',
            },
        }
        pieces = expand_life_virtual_shots([card])
        switches = [shot for shot in pieces if shot['life'].get('motion') == 'state']
        follow = pieces[1:]
        self.assertEqual(len(switches), 1)
        self.assertEqual(switches[0]['life']['change_at'], 0.35)
        self.assertEqual(switches[0]['life']['state_before'], 'open')
        self.assertEqual(switches[0]['life']['state_after'], 'booked')
        self.assertEqual(switches[0]['file'], 'plate.png')
        self.assertLessEqual(switches[0]['duration'], 3)
        self.assertTrue(follow)
        self.assertTrue(all(shot['file'] == 'plate.png' and shot['key'] == 'card' for shot in follow))
        self.assertTrue(all(shot['duration'] <= 3 for shot in follow))
        self.assertTrue(all(
            shot['life'].get('motion') != 'state'
            and 'change_at' not in shot['life']
            and 'state_before' not in shot['life']
            and 'state_after' not in shot['life']
            and shot['life'].get('text_layer') == 'Maya · booked'
            for shot in follow
        ))
        self.assertAlmostEqual(sum(shot['duration'] for shot in pieces), 10, places=6)
        self.assertEqual(repeated_state_switches(pieces), [])
        self.assertEqual(card['life']['state_after'], 'booked')

    def test_after_src_followups_use_the_public_plate(self):
        state = {
            'file': 'before.png', 'key': 'before', 'src': 'media/before.png', 'duration': 9,
            'life': {
                'motion': 'state', 'after_src': 'media/after.png', 'change_at': 0.42,
                'state_before': 'open', 'state_after': 'booked',
            },
        }
        pieces = expand_life_virtual_shots([state])
        head, follow = pieces[0], pieces[1:]
        self.assertEqual(head['life']['motion'], 'state')
        self.assertEqual(head['life']['change_at'], 0.42)
        self.assertEqual(head['life']['after_src'], 'media/after.png')
        self.assertEqual(head['file'], 'before.png')
        self.assertLessEqual(head['duration'], 1)
        self.assertGreaterEqual(len(follow), 2)
        self.assertTrue(all(
            shot.get('src') == 'media/after.png'
            and shot.get('key') == 'after'
            and 'file' not in shot
            and shot['life'].get('motion') != 'state'
            and 'change_at' not in shot['life']
            and 'after_src' not in shot['life']
            for shot in follow
        ))
        self.assertTrue(all(shot['duration'] <= 3 for shot in pieces))
        self.assertAlmostEqual(sum(shot['duration'] for shot in pieces), 9, places=6)
        self.assertEqual(repeated_state_switches(pieces), [])

    def test_short_and_exact_three_second_stills_are_not_hard_cut(self):
        opener = {'file': 'a.png', 'duration': 2.0, 'life': {'motion': 'hold', 'text_layer': 'Maya'}}
        exact = {'file': 'a.png', 'duration': 3.0, 'life': {'motion': 'push'}}
        stale = life_tiktok_pacing_issues([opener])
        self.assertTrue(any(item.startswith('first visual change') for item in stale))
        pieces = expand_life_virtual_shots([opener, exact])
        self.assertEqual([shot['duration'] for shot in pieces], [2.0, 3.0])
        self.assertEqual(pieces[0]['life']['motion'], 'push')
        self.assertTrue(pieces[0]['life']['virtual_camera'])
        self.assertEqual(pieces[0]['life']['text_layer'], 'Maya')
        self.assertNotEqual(pieces[0]['life']['zoom_from'], pieces[0]['life']['zoom_to'])
        self.assertEqual(pieces[1]['life']['motion'], 'push')
        self.assertNotIn('virtual_camera', pieces[1]['life'])
        self.assertEqual(opener['life']['motion'], 'hold')
        self.assertEqual(life_tiktok_pacing_issues(pieces), [])

    def test_cross_scene_scheduled_starts_shift_onto_the_cursor(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            shots = [
                {'duration': 30, 'scene_number': 1, 'file': 'a.png'},
                {'duration': 30, 'scene_number': 1, 'file': 'b.png'},
                {'duration': 30, 'scene_number': 2, 'file': 'c.png'},
                {'duration': 30, 'scene_number': 2, 'file': 'd.png'},
            ]
            tracks = _voices(root, [1.0, 1.0], starts=[0, 1000], scene=1)
            tracks += _voices(root, [1.0, 1.0], starts=[60000, 64000], scene=2)
            _, captions = build_voice_locked_timeline(
                {'timeline_mode': 'voice_locked', 'variant': 'life', 'skip_intro': True},
                shots, tracks, 24, hold_authored_span=True, max_voice_gap=MAX_LIFE_VOICE_GAP,
            )
        self.assertEqual(tracks[0]['start_ms'], 0)
        self.assertEqual(tracks[1]['start_ms'], 1000)
        scene_cursor = 1.0 + 1.0 + VOICE_TAIL
        self.assertAlmostEqual(tracks[2]['start_ms'] / 1000, scene_cursor, delta=0.002)
        self.assertAlmostEqual(
            tracks[3]['start_ms'] / 1000,
            scene_cursor + 1.0 + MAX_LIFE_VOICE_GAP,
            delta=0.002,
        )
        self.assertLess(tracks[2]['start_ms'], 5000)
        self.assertTrue(all(gap <= MAX_LIFE_VOICE_GAP + 1e-6 or gap <= VOICE_TAIL + 1e-6 for gap in inter_voice_gaps(tracks)))
        intra = []
        for earlier, later in ((0, 1), (2, 3)):
            intra.append(tracks[later]['start_ms'] / 1000 - (tracks[earlier]['start_ms'] / 1000 + 1.0))
        self.assertTrue(all(gap <= MAX_LIFE_VOICE_GAP + 1e-6 for gap in intra), intra)
        self.assertEqual(len(captions), 4)
        for cue, track in zip(captions, tracks):
            self.assertEqual(cue['from'], frame(track['start_ms'] / 1000, 24))
            self.assertLess(cue['from'], cue['to'])
        scene_two = scene_cursor + 1.0 + MAX_LIFE_VOICE_GAP + 1.0 + VOICE_TAIL
        self.assertAlmostEqual(sum(shot['duration'] for shot in shots if shot['scene_number'] == 1), scene_cursor, delta=0.01)
        self.assertAlmostEqual(sum(shot['duration'] for shot in shots if shot['scene_number'] == 2), scene_two - scene_cursor, delta=0.01)
        self.assertLess(sum(shot['duration'] for shot in shots), 8)

    def test_life_cta_seconds_follow_the_delivery(self):
        self.assertEqual(life_cta_seconds({'variant': 'story'}), 3.8)
        self.assertEqual(life_cta_seconds({'variant': 'life'}), 8.5)
        self.assertEqual(life_cta_seconds({'variant': 'life'}, width=1080, height=1920), 2.5)
        self.assertEqual(life_cta_seconds({'variant': 'life', 'fromart_export': {'cut': 'short'}}), 2.5)
        self.assertEqual(life_cta_seconds({'variant': 'life', 'platform': 'tiktok'}), 2.5)
        self.assertEqual(life_cta_seconds({'variant': 'life', 'no_cta': True}), 0)
        self.assertEqual(life_cta_seconds({
            'variant': 'life', 'promotion_preset': 'none', 'fromart_export': {'cut': 'short'},
        }), 0)
        self.assertEqual(life_cta_seconds({
            'variant': 'life', 'fromart_export': {'cta': 'none'},
        }), 0)

    def test_pacing_check_accepts_a_capped_virtual_timeline_and_flags_the_old_one(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            shots = [
                {'duration': 80, 'scene_number': 1, 'file': 'plate.png', 'key': 'plate',
                 'life': {'motion': 'hold'}},
                {'duration': 20, 'scene_number': 1, 'file': 'plate.png', 'key': 'state',
                 'life': {'motion': 'state', 'after_file': 'after.png', 'change_at': 0.42,
                          'state_before': 'open', 'state_after': 'booked'}},
            ]
            tracks = _voices(root, [1.2, 1.4, 1.1, 1.3])
            build_voice_locked_timeline(
                {'timeline_mode': 'voice_locked', 'variant': 'life', 'skip_intro': True},
                shots, tracks, 24, hold_authored_span=True, max_voice_gap=MAX_LIFE_VOICE_GAP,
            )
            paced = expand_life_virtual_shots(shots)
        issues = life_tiktok_pacing_issues(paced, tracks, cta_seconds=2.5, cta_expected=2.5)
        self.assertEqual(issues, [])
        stale = life_tiktok_pacing_issues(
            [{'duration': 60, 'file': 'plate.png', 'life': {'motion': 'hold'}}],
            [{'scene_number': 1, 'start_ms': 0, '_duration': 1.0},
             {'scene_number': 1, 'start_ms': 20000, '_duration': 1.0}],
            cta_seconds=8.5, cta_expected=2.5,
        )
        self.assertTrue(any(item.startswith('synthesized silence') for item in stale))
        self.assertTrue(any(item.startswith('shot ') for item in stale))
        self.assertTrue(any(item.startswith('median shot') for item in stale))
        self.assertTrue(any(item.startswith('first visual change') for item in stale))
        self.assertTrue(any(item.startswith('cta ') for item in stale))
        self.assertTrue(all(shot['duration'] <= 3.05 for shot in paced))
        uneven = life_tiktok_pacing_issues([
            {'duration': 1.0, 'file': 'a.png', 'life': {'motion': 'push'}},
            {'duration': 3.5, 'file': 'b.png', 'life': {'motion': 'push'}},
            {'duration': 1.2, 'file': 'c.png', 'life': {'motion': 'punch'}},
        ])
        self.assertTrue(any(item.startswith('shot 2 ') for item in uneven))
        self.assertFalse(any(item.startswith('median') for item in uneven))
        duplicated = life_tiktok_pacing_issues([
            {'duration': 1.0, 'file': 'a.png', 'life': {
                'motion': 'state', 'after_file': 'b.png', 'change_at': 0.4,
                'state_before': 'open', 'state_after': 'booked', 'virtual_phase': 'state',
            }},
            {'duration': 1.0, 'file': 'b.png', 'life': {
                'motion': 'state', 'after_file': 'b.png', 'change_at': 0.4,
                'state_before': 'open', 'state_after': 'booked', 'virtual_phase': 'again',
            }},
        ])
        self.assertTrue(any(item.startswith('repeated state switch') for item in duplicated))

    def test_caption_words_follow_each_chunk_of_the_wav(self):
        text = '甲' * 30
        spoken = [
            {'text': '甲', 'start': 0.25, 'end': 1.10},
            {'text': '乙', 'start': 2.55, 'end': 2.90},
        ]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = root / 'line.wav'
            _wav(path, 3.0)
            shots = [{'duration': 8, 'scene_number': 1}]
            tracks = [{
                'file': str(path), 'scene_number': 1, 'dialogue_number': 1,
                'caption_text': text, 'speaker': '旁白', 'start_ms': 0,
                'word_timings': spoken,
            }]
            _, captions = build_voice_locked_timeline(
                {'timeline_mode': 'voice_locked', 'skip_intro': True},
                shots, tracks, 24,
            )
            duration = float(tracks[0]['_duration'])
        chunks = subtitle_chunks(text, '旁白')
        total = sum(max(1, len(chunk.replace(' ', ''))) for chunk in chunks)
        offset = 0.0
        expected = []
        for chunk in chunks:
            length = duration * max(1, len(chunk.replace(' ', ''))) / total
            expected.append(align_caption_tokens(chunk, spoken, offset, offset + length))
            offset += length
        self.assertEqual(len(captions), 2)
        self.assertEqual([cue['words'] for cue in captions], expected)
        self.assertGreater(captions[0]['words'][0]['start'], 0.2)
        self.assertLess(captions[0]['words'][-1]['end'], 2.4)
        self.assertLess(captions[1]['words'][0]['start'], 0.3)
        self.assertGreater(captions[1]['words'][-1]['end'], 0.4)
        self.assertLess(captions[1]['words'][-1]['end'], 0.6)

    def test_caption_without_timings_leaves_words_for_the_player(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = root / 'line.wav'
            _wav(path, 1.0)
            shots = [{'duration': 4, 'scene_number': 1}]
            tracks = [{
                'file': str(path), 'scene_number': 1, 'dialogue_number': 1,
                'caption_text': '你好', 'speaker': '旁白', 'start_ms': 0,
            }]
            _, captions = build_voice_locked_timeline(
                {'timeline_mode': 'voice_locked', 'skip_intro': True},
                shots, tracks, 24,
            )
        self.assertEqual(captions[0]['text'], '你好')
        self.assertNotIn('words', captions[0])
        self.assertLess(captions[0]['from'], captions[0]['to'])

    def test_relative_sidecar_resolves_beside_the_wav_and_from_its_parents(self):
        spoken = [
            {'text': '你', 'start': 0.2, 'end': 0.55},
            {'text': '好', 'start': 0.55, 'end': 0.9},
        ]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            beside = root / 'media' / 'tts'
            beside.mkdir(parents=True)
            wav = beside / 'line.wav'
            _wav(wav, 1.0)
            (beside / 'line.words.json').write_text(
                json.dumps({'words': spoken}, ensure_ascii=False), encoding='utf-8',
            )
            duration = media_duration(wav)
            moved = root / 'renders'
            moved.mkdir()
            moved_wav = moved / 'line.wav'
            _wav(moved_wav, 1.0)
            elsewhere = root / 'elsewhere'
            elsewhere.mkdir()
            shots = [{'duration': 4, 'scene_number': 1}]
            sibling_track = {
                'file': str(wav), 'scene_number': 1, 'dialogue_number': 1,
                'caption_text': '你好', 'speaker': '旁白', 'start_ms': 0,
                'word_timings_file': 'media/tts/line.words.json',
            }
            parent_track = {
                'file': str(moved_wav), 'scene_number': 1, 'dialogue_number': 1,
                'caption_text': '你好', 'speaker': '旁白', 'start_ms': 0,
                'word_timings_file': 'media/tts/line.words.json',
            }
            previous = Path.cwd()
            try:
                os.chdir(elsewhere)
                _, sibling_cues = build_voice_locked_timeline(
                    {'timeline_mode': 'voice_locked', 'skip_intro': True},
                    shots, [sibling_track], 24,
                )
                _, parent_cues = build_voice_locked_timeline(
                    {'timeline_mode': 'voice_locked', 'skip_intro': True},
                    [{'duration': 4, 'scene_number': 1}], [parent_track], 24,
                )
            finally:
                os.chdir(previous)
        expected = align_caption_tokens('你好', spoken, 0.0, duration)
        self.assertEqual(sibling_cues[0]['words'], expected)
        self.assertEqual(parent_cues[0]['words'], expected)
        self.assertGreater(sibling_cues[0]['words'][0]['start'], 0.1)

    def test_inline_timings_win_and_a_broken_sidecar_does_not_drop_the_line(self):
        inline = [
            {'text': '你', 'start': 0.4, 'end': 0.7},
            {'text': '好', 'start': 0.7, 'end': 1.1},
        ]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            wav = root / 'line.wav'
            _wav(wav, 1.2)
            broken = root / 'bad.words.json'
            broken.write_text('{', encoding='utf-8')
            shots = [{'duration': 4, 'scene_number': 1}]
            broken_track = {
                'file': str(wav), 'scene_number': 1, 'dialogue_number': 1,
                'caption_text': '你好', 'speaker': '旁白', 'start_ms': 0,
                'word_timings_file': str(broken),
            }
            inline_track = {
                **broken_track,
                'word_timings': inline,
                'word_timings_file': 'missing/relative.words.json',
            }
            _, broken_cues = build_voice_locked_timeline(
                {'timeline_mode': 'voice_locked', 'skip_intro': True},
                shots, [broken_track], 24,
            )
            _, inline_cues = build_voice_locked_timeline(
                {'timeline_mode': 'voice_locked', 'skip_intro': True},
                [{'duration': 4, 'scene_number': 1}], [dict(inline_track)], 24,
            )
        self.assertEqual(broken_cues[0]['text'], '你好')
        self.assertNotIn('words', broken_cues[0])
        self.assertEqual(
            inline_cues[0]['words'],
            align_caption_tokens('你好', inline, 0.0, 1.2),
        )

    def test_synthesize_does_not_import_timeline_common(self):
        root = Path(__file__).resolve().parents[1]
        probe = (
            'import renderer.synthesize as synthesize\n'
            'from pathlib import Path\n'
            'text = Path(synthesize.__file__).read_text(encoding="utf-8")\n'
            'assert "timeline_common" not in text\n'
            'import renderer.timeline_common\n'
        )
        completed = subprocess.run(
            [sys.executable, '-c', probe],
            cwd=root, capture_output=True, text=True, timeout=60,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)


if __name__ == '__main__':
    unittest.main()
