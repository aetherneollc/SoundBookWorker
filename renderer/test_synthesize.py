import json
import os
import sys
import tempfile
import unittest
import wave
from pathlib import Path
from unittest import mock

from renderer.synthesize import (
    DEFAULT_VOICE,
    align_caption_tokens,
    align_word_timings,
    boundaries_to_words,
    caption_words_in_window,
    distribute_token_timings,
    edge_audio_filter,
    edge_ffmpeg_command,
    normalize_tts_text,
    publish_word_timings,
    resolve_edge_voice,
    resolve_moss_voice,
    speech_cache_id,
    synthesize,
    word_timing_sidecar,
    write_edge_mp3,
)


class SpeechCacheTests(unittest.TestCase):
    def setUp(self):
        self._tts_env = os.environ.pop('SOUNDBOOK_TTS_ENGINE', None)

    def tearDown(self):
        if self._tts_env is None:
            os.environ.pop('SOUNDBOOK_TTS_ENGINE', None)
        else:
            os.environ['SOUNDBOOK_TTS_ENGINE'] = self._tts_env

    def test_reuses_identical_text_voice_and_language(self):
        expected = speech_cache_id('zh', 'Weiguo', '  下一站是月球。  ')
        self.assertEqual(expected, speech_cache_id('zh', 'Weiguo', '下一站是月球。'))

    def test_changes_identity_when_text_voice_or_language_changes(self):
        base = speech_cache_id('zh', 'Weiguo', '下一站是月球。')
        self.assertNotEqual(base, speech_cache_id('zh', 'Saki', '下一站是月球。'))
        self.assertNotEqual(base, speech_cache_id('en', 'Weiguo', '下一站是月球。'))
        self.assertNotEqual(base, speech_cache_id('zh', 'Weiguo', '下一站是火星。'))

    def test_cached_rerender_links_audio_without_importing_moss_runtime(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            cache = root / 'media' / 'moss'
            cache.mkdir(parents=True)
            intro = cache / 'intro.wav'
            intro.write_bytes(b'0' * 4096)
            track_path = cache / f"line-{speech_cache_id('moss-v2:zh', 'Weiguo', '准备出发。')}.wav"
            track_path.write_bytes(b'1' * 4096)
            manifest = root / 'manifest.json'
            manifest.write_text(json.dumps({
                'tts_engine': 'moss', 'language': 'zh', 'intro_tts_text': '第八集。',
                'audio_tracks': [{'tts_text': '准备出发。', 'tts_voice': 'Weiguo'}],
            }), encoding='utf-8')
            original_cwd = Path.cwd()
            try:
                os.chdir(root)
                with mock.patch('renderer.synthesize.load_moss_runtime', side_effect=AssertionError('runtime imported')):
                    synthesize(manifest)
            finally:
                os.chdir(original_cwd)
            linked = json.loads(manifest.read_text(encoding='utf-8'))
            self.assertEqual(Path(linked['intro_voice_file']), Path('media/moss/intro.wav'))
            self.assertEqual(Path(linked['audio_tracks'][0]['file']), track_path.relative_to(root))


class NormalizeTests(unittest.TestCase):
    def test_drops_stage_directions_and_control_characters(self):
        text = normalize_tts_text('（轻笑）你好\x00 [停顿]\n世界', 'zh')
        self.assertEqual(text, '你好 世界')
        self.assertNotIn('轻笑', text)
        self.assertNotIn('停顿', text)

    def test_rewrites_chinese_codes_percents_decimals_and_temperature(self):
        text = normalize_tts_text('AT-1 电量 15%，温差 0.5，舱温 0.5℃。', 'zh')
        self.assertEqual(text, 'A T 一号 电量 百分之十五，温差 零点五，舱温 零点五摄氏度。')

    def test_rewrites_english_codes_and_units_without_chinese_numerals(self):
        text = normalize_tts_text('AT-1 is at 15% and 0.5°C.', 'en')
        self.assertIn('A T 1', text)
        self.assertIn('15 percent', text)
        self.assertIn('0.5 degrees Celsius', text)
        self.assertNotIn('一号', text)
        self.assertNotIn('%', text)


class EdgeVoiceTests(unittest.TestCase):
    def test_maps_moss_aliyun_character_and_direct_names(self):
        cases = {
            ('Xiaoyu', 'zh', '林岚'): 'zh-CN-XiaoxiaoNeural',
            ('longxiaochun', 'zh', ''): 'zh-CN-XiaoxiaoNeural',
            ('女性主声线', 'zh', ''): 'zh-CN-XiaoxiaoNeural',
            ('Junhao', 'zh', '陈工'): 'zh-CN-YunxiNeural',
            ('longcheng', 'zh', ''): 'zh-CN-YunxiNeural',
            ('Weiguo', 'zh', '旁白'): 'zh-CN-YunyangNeural',
            ('longhua', 'zh', ''): 'zh-CN-YunyangNeural',
            ('Zhiming', 'zh', '阿拓'): 'zh-CN-YunjianNeural',
            ('longshu', 'zh', ''): 'zh-CN-YunjianNeural',
            ('Yuewen', 'zh', ''): 'zh-CN-XiaoyiNeural',
            ('longanyang', 'zh', ''): 'zh-CN-XiaoyiNeural',
            ('Lingyu', 'zh', ''): 'zh-CN-XiaochenNeural',
            ('Nathan', 'en', ''): 'en-US-AndrewMultilingualNeural',
            ('Adam', 'en', ''): 'en-US-BrianNeural',
            ('Ava', 'en', ''): 'en-US-AvaMultilingualNeural',
            ('Bella', 'en', ''): 'en-US-JennyNeural',
            ('Saki', 'ja', ''): 'ja-JP-NanamiNeural',
            ('Soyo', 'ja', ''): 'ja-JP-NanamiNeural',
            ('Mortis', 'ja', ''): 'ja-JP-KeitaNeural',
            ('Xiaoyu', 'ko', ''): 'ko-KR-SunHiNeural',
            ('Junhao', 'ko', ''): 'ko-KR-InJoonNeural',
            ('zh-CN-YunxiNeural', 'zh', '阿拓'): 'zh-CN-YunxiNeural',
        }
        for (voice, language, speaker), expected in cases.items():
            self.assertEqual(resolve_edge_voice(voice, language, speaker), expected, voice)

    def test_multilingual_aliases_fall_back_only_when_the_catalog_omits_them(self):
        listed = {'en-US-AndrewMultilingualNeural', 'en-US-AvaMultilingualNeural'}
        self.assertEqual(resolve_edge_voice('Nathan', 'en', '', listed), 'en-US-AndrewMultilingualNeural')
        self.assertEqual(resolve_edge_voice('Ava', 'en', '', listed), 'en-US-AvaMultilingualNeural')
        self.assertEqual(resolve_edge_voice('Nathan', 'en', '', {'en-US-AndrewNeural'}), 'en-US-AndrewNeural')
        self.assertEqual(resolve_edge_voice('Ava', 'en', '', set()), 'en-US-AriaNeural')
        self.assertEqual(resolve_edge_voice('Junhao', 'zh', '陈工', {'en-US-AndrewNeural'}), 'zh-CN-YunxiNeural')
        self.assertEqual(resolve_edge_voice('en-US-AndrewNeural', 'en', '', set()), 'en-US-AndrewNeural')

    def test_robot_speaker_uses_a_clear_voice_and_a_gentle_eq(self):
        self.assertEqual(resolve_edge_voice('Weiguo', 'zh', '阿拓 AT-1'), 'zh-CN-YunjianNeural')
        robot = edge_audio_filter('阿拓')
        human = edge_audio_filter('林岚')
        self.assertIn('highpass=f=100', robot)
        self.assertIn('equalizer=f=3200', robot)
        self.assertNotIn('bandpass=', robot)
        self.assertNotIn('highpass=', human)
        for filt in (robot, human):
            self.assertEqual(filt.count('start_silence=0.04'), 2)
            self.assertIn('areverse', filt)
            self.assertNotIn('stop_periods', filt)
            self.assertIn('loudnorm=I=-18:TP=-2:LRA=8', filt)

    def test_ffmpeg_command_targets_24k_mono_pcm(self):
        command = edge_ffmpeg_command('ffmpeg-bin', Path('in.mp3'), Path('out.wav'), '林岚')
        self.assertEqual(command[0], 'ffmpeg-bin')
        self.assertIn('24000', command)
        self.assertIn('pcm_s16le', command)
        self.assertIn('1', command)


class EdgeSynthesizeTests(unittest.TestCase):
    def setUp(self):
        self._tts_env = os.environ.pop('SOUNDBOOK_TTS_ENGINE', None)

    def tearDown(self):
        if self._tts_env is None:
            os.environ.pop('SOUNDBOOK_TTS_ENGINE', None)
        else:
            os.environ['SOUNDBOOK_TTS_ENGINE'] = self._tts_env

    def test_cache_hit_skips_edge_and_ffmpeg(self):
        text = normalize_tts_text('准备出发。', 'zh')
        voice = resolve_edge_voice('Weiguo', 'zh', '旁白')
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            cache = root / 'media' / 'tts'
            cache.mkdir(parents=True)
            track_path = cache / f"line-{speech_cache_id('edge:zh', voice, text)}.wav"
            track_path.write_bytes(b'1' * 4096)
            manifest = root / 'manifest.json'
            manifest.write_text(json.dumps({
                'tts_engine': 'edge', 'language': 'zh',
                'audio_tracks': [{'tts_text': '准备出发。', 'tts_voice': 'Weiguo', 'speaker': '旁白'}],
            }), encoding='utf-8')
            original_cwd = Path.cwd()
            try:
                os.chdir(root)
                with mock.patch('renderer.synthesize.write_edge_mp3', side_effect=AssertionError('network')), \
                     mock.patch('renderer.synthesize.convert_speech_wav', side_effect=AssertionError('ffmpeg')):
                    synthesize(manifest)
            finally:
                os.chdir(original_cwd)
            linked = json.loads(manifest.read_text(encoding='utf-8'))
            self.assertEqual(Path(linked['audio_tracks'][0]['file']), track_path.relative_to(root))

    def test_env_override_uses_edge_cache_for_a_moss_manifest(self):
        text = normalize_tts_text('准备出发。', 'zh')
        voice = resolve_edge_voice('Weiguo', 'zh', '')
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            cache = root / 'media' / 'tts'
            cache.mkdir(parents=True)
            track_path = cache / f"line-{speech_cache_id('edge:zh', voice, text)}.wav"
            track_path.write_bytes(b'1' * 4096)
            manifest = root / 'manifest.json'
            manifest.write_text(json.dumps({
                'tts_engine': 'moss', 'language': 'zh',
                'audio_tracks': [{'tts_text': '准备出发。', 'tts_voice': 'Weiguo'}],
            }), encoding='utf-8')
            original_cwd = Path.cwd()
            os.environ['SOUNDBOOK_TTS_ENGINE'] = 'edge'
            try:
                os.chdir(root)
                with mock.patch('renderer.synthesize.load_moss_runtime', side_effect=AssertionError('moss')), \
                     mock.patch('renderer.synthesize.write_edge_mp3', side_effect=AssertionError('network')):
                    synthesize(manifest)
            finally:
                os.chdir(original_cwd)
            linked = json.loads(manifest.read_text(encoding='utf-8'))
            self.assertEqual(Path(linked['audio_tracks'][0]['file']), track_path.relative_to(root))

    def test_edge_mock_normalizes_text_maps_voice_and_retries(self):
        calls = []

        def flaky_save(text, voice, rate, destination):
            calls.append((text, voice, rate))
            if len(calls) < 3:
                raise TimeoutError('network')
            destination.write_bytes(b'ID3' + b'\x00' * 200)

        def fake_convert(source, destination, speaker=''):
            self.assertTrue(source.exists())
            destination.write_bytes(b'R' * 4096)

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manifest = root / 'manifest.json'
            manifest.write_text(json.dumps({
                'tts_engine': 'edge', 'language': 'zh',
                'audio_tracks': [{
                    'tts_text': '（点头）AT-1 还有 15%。',
                    'tts_voice': 'Xiaoyu',
                    'speaker': '林岚',
                }],
            }), encoding='utf-8')
            original_cwd = Path.cwd()
            try:
                os.chdir(root)
                with mock.patch('renderer.synthesize.write_edge_mp3', side_effect=flaky_save), \
                     mock.patch('renderer.synthesize.convert_speech_wav', side_effect=fake_convert), \
                     mock.patch('renderer.synthesize.edge_voice_names', side_effect=AssertionError('catalog')), \
                     mock.patch('renderer.synthesize.time.sleep'):
                    synthesize(manifest)
            finally:
                os.chdir(original_cwd)
            linked = json.loads(manifest.read_text(encoding='utf-8'))
        self.assertEqual(len(calls), 3)
        self.assertEqual(calls[-1][0], 'A T 一号 还有 百分之十五。')
        self.assertEqual(calls[-1][1], 'zh-CN-XiaoxiaoNeural')
        self.assertEqual(calls[-1][2], '+12%')
        self.assertTrue(str(linked['audio_tracks'][0]['file']).startswith('media/tts/line-'))


class MossCompatibilityTests(unittest.TestCase):
    def setUp(self):
        self._tts_env = os.environ.pop('SOUNDBOOK_TTS_ENGINE', None)

    def tearDown(self):
        if self._tts_env is None:
            os.environ.pop('SOUNDBOOK_TTS_ENGINE', None)
        else:
            os.environ['SOUNDBOOK_TTS_ENGINE'] = self._tts_env

    def test_moss_normalizes_text_and_falls_back_when_wetext_errors(self):
        calls = []

        class Runtime:
            def list_builtin_voices(self):
                return [{'voice': 'Weiguo'}, {'voice': 'Xiaoyu'}, {'voice': 'Junhao'}]

            def synthesize(self, **kwargs):
                calls.append(kwargs)
                if kwargs.get('enable_wetext') is True:
                    raise RuntimeError('wetext is not installed')
                Path(kwargs['output_audio_path']).write_bytes(b'z' * 5000)
                return {'text_chunks': ['ok']}

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manifest = root / 'manifest.json'
            manifest.write_text(json.dumps({
                'tts_engine': 'moss', 'language': 'zh',
                'intro_tts_text': '（开场）第八集。',
                'intro_tts_voice': 'Junhao',
                'audio_tracks': [{'tts_text': 'AT-1 电量 15%。', 'tts_voice': 'Xiaoyu', 'speaker': '林岚'}],
            }), encoding='utf-8')
            original_cwd = Path.cwd()
            try:
                os.chdir(root)
                with mock.patch('renderer.synthesize.load_moss_runtime', return_value=Runtime()), \
                     mock.patch('renderer.synthesize.tighten_pacing') as pacing:
                    synthesize(manifest)
            finally:
                os.chdir(original_cwd)
            linked = json.loads(manifest.read_text(encoding='utf-8'))
        self.assertTrue(any(call.get('enable_wetext') is True for call in calls))
        spoken = [call['text'] for call in calls if call.get('enable_wetext') is False]
        self.assertIn('A T 一号 电量 百分之十五。', spoken)
        self.assertTrue(all('（' not in text and '%' not in text for text in spoken))
        self.assertGreaterEqual(pacing.call_count, 1)
        self.assertEqual(Path(linked['intro_voice_file']), Path('media/moss/intro.wav'))
        self.assertTrue(str(linked['audio_tracks'][0]['file']).startswith('media/moss/line-'))

    def test_compact_speech_pauses_trims_outer_and_compresses_mid_silence(self):
        import array
        from renderer.synthesize import compact_speech_pauses

        rate = 24000
        def tone(sec: float, amp: int = 4000) -> list[int]:
            return [amp if (i % 40) < 20 else -amp for i in range(int(sec * rate))]

        def silence(sec: float) -> list[int]:
            return [0] * int(sec * rate)

        pcm = array.array("h", silence(0.5) + tone(0.4) + silence(1.5) + tone(0.4) + silence(0.5))
        with tempfile.TemporaryDirectory() as directory:
            wav = Path(directory) / "line.wav"
            with wave.open(str(wav), "wb") as handle:
                handle.setnchannels(1)
                handle.setsampwidth(2)
                handle.setframerate(rate)
                handle.writeframes(pcm.tobytes())
            compact_speech_pauses(wav)
            with wave.open(str(wav), "rb") as handle:
                duration = handle.getnframes() / handle.getframerate()
                self.assertGreaterEqual(duration, 0.85)
                self.assertLessEqual(duration, 1.15)

    def test_moss_omits_wetext_when_the_runtime_rejects_the_argument(self):
        calls = []

        class Runtime:
            def synthesize(self, **kwargs):
                calls.append(kwargs)
                if 'enable_wetext' in kwargs:
                    raise TypeError("unexpected keyword argument 'enable_wetext'")
                return {'text_chunks': ['ok']}

        from renderer.synthesize import moss_synthesize

        moss_synthesize(Runtime(), text='准备出发。', voice='Weiguo', output_audio_path=Path('out.wav'))
        self.assertEqual(calls[-1], {'text': '准备出发。', 'voice': 'Weiguo', 'output_audio_path': Path('out.wav')})
        self.assertTrue(any(call.get('enable_wetext') is True for call in calls))
        self.assertTrue(any(call.get('enable_wetext') is False for call in calls))

    def test_default_and_sultry_voices_resolve_to_moss_sultry_females(self):
        self.assertEqual(DEFAULT_VOICE, {'zh': 'Meiyin', 'en': 'Siren', 'ja': 'Meiyin', 'ko': 'Meiyin'})
        self.assertEqual(resolve_moss_voice('Meiyin', 'zh'), 'Lingyu')
        self.assertEqual(resolve_moss_voice('Siren', 'en'), 'Ava')
        self.assertEqual(resolve_moss_voice('Meiyin', 'ja'), 'Mortis')
        self.assertEqual(resolve_moss_voice('魅音', 'ko'), 'Lingyu')
        self.assertEqual(resolve_moss_voice('longxiaochun', 'zh'), 'Lingyu')
        self.assertEqual(resolve_moss_voice('Meiyin', 'zh', {'Weiguo', 'Xiaoyu'}), 'Xiaoyu')

        voices_used = []

        class Runtime:
            def list_builtin_voices(self):
                return [{'voice': 'Weiguo'}, {'voice': 'Lingyu'}, {'voice': 'Xiaoyu'}]

            def synthesize(self, **kwargs):
                voices_used.append(kwargs['voice'])
                Path(kwargs['output_audio_path']).write_bytes(b'z' * 5000)
                return {'text_chunks': ['ok']}

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manifest = root / 'manifest.json'
            manifest.write_text(json.dumps({
                'tts_engine': 'moss', 'language': 'zh',
                'audio_tracks': [
                    {'tts_text': '深夜便利店的灯还亮着。'},
                    {'tts_text': '门铃响了一声。', 'tts_voice': 'Meiyin'},
                ],
            }), encoding='utf-8')
            original_cwd = Path.cwd()
            try:
                os.chdir(root)
                with mock.patch('renderer.synthesize.load_moss_runtime', return_value=Runtime()), \
                     mock.patch('renderer.synthesize.tighten_pacing'):
                    synthesize(manifest)
                self.assertEqual(voices_used, ['Lingyu', 'Lingyu'])
                # Rerender must hit cache without importing MOSS runtime.
                with mock.patch('renderer.synthesize.load_moss_runtime', side_effect=AssertionError('runtime imported')):
                    synthesize(manifest)
            finally:
                os.chdir(original_cwd)
            linked = json.loads(manifest.read_text(encoding='utf-8'))
            expected_0 = root / 'media' / 'moss' / f"line-{speech_cache_id('moss-v2:zh', 'Lingyu', '深夜便利店的灯还亮着。')}.wav"
            self.assertEqual(Path(linked['audio_tracks'][0]['file']), expected_0.relative_to(root))


def _pcm_wav(path: Path, seconds: float = 0.5, rate: int = 24000) -> None:
    frames = int(seconds * rate)
    with wave.open(str(path), 'wb') as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        handle.writeframes(b'\x00\x00' * frames)


class WordTimingTests(unittest.TestCase):
    def test_word_boundary_ticks_become_seconds(self):
        words = boundaries_to_words([
            {'type': 'audio', 'data': b'nope'},
            {'type': 'WordBoundary', 'offset': 5_000_000, 'duration': 3_000_000, 'text': 'Hello'},
            {'type': 'SentenceBoundary', 'offset': 1, 'duration': 1, 'text': 'ignored'},
            {'type': 'WordBoundary', 'offset': 9_000_000, 'duration': 4_000_000, 'text': 'there'},
        ])
        self.assertEqual(words, [
            {'text': 'Hello', 'start': 0.5, 'end': 0.8},
            {'text': 'there', 'start': 0.9, 'end': 1.3},
        ])

    def test_token_weights_cover_the_line_and_keep_punctuation_light(self):
        zh = distribute_token_timings('你好', 1)
        self.assertEqual([word['text'] for word in zh], ['你', '好'])
        self.assertAlmostEqual(zh[0]['end'] - zh[0]['start'], 0.5, places=3)
        self.assertAlmostEqual(zh[-1]['end'], 1, places=4)
        weighted = distribute_token_timings('你，好', 2.25)
        self.assertEqual([word['text'] for word in weighted], ['你', '，', '好'])
        self.assertAlmostEqual(weighted[1]['end'] - weighted[1]['start'], 0.25, places=3)
        self.assertGreater(weighted[0]['end'] - weighted[0]['start'], weighted[1]['end'] - weighted[1]['start'])
        english = distribute_token_timings('Hi there', 4.2)
        self.assertEqual([word['text'] for word in english], ['Hi', 'there'])
        self.assertGreater(english[1]['end'] - english[1]['start'], english[0]['end'] - english[0]['start'])
        self.assertAlmostEqual(english[-1]['end'], 4.2, places=4)

    def test_alignment_removes_leading_trim_and_stays_inside_the_wav(self):
        aligned = align_word_timings(
            [{'text': 'Hello', 'start': 0.5, 'end': 0.8}, {'text': 'there', 'start': 0.9, 'end': 1.4}],
            1.6,
            2.0,
        )
        self.assertAlmostEqual(aligned[0]['start'], 0.1, places=4)
        self.assertAlmostEqual(aligned[0]['end'], 0.4, places=4)
        self.assertLessEqual(aligned[-1]['end'], 1.6)
        scaled = align_word_timings([{'text': '长', 'start': 0.0, 'end': 2.0}], 1.0, None)
        self.assertAlmostEqual(scaled[0]['end'], 1.0, places=4)

    def test_caption_window_keeps_the_word_that_belongs_to_this_chunk(self):
        spoken = [
            {'text': 'A', 'start': 0.0, 'end': 0.4},
            {'text': 'T', 'start': 0.4, 'end': 0.9},
            {'text': 'next', 'start': 0.8, 'end': 1.6},
        ]
        # A ends before the window's midpoint test: its middle is at 0.2, so the
        # previous chunk owns it. T's middle is inside. next's middle is at 1.2,
        # which belongs to the following chunk even though the word overlaps 0.8.
        clipped = caption_words_in_window(spoken, 0.3, 0.8)
        self.assertEqual([word['text'] for word in clipped], ['T'])
        self.assertAlmostEqual(clipped[0]['start'], 0.1, places=4)
        self.assertAlmostEqual(clipped[0]['end'], 0.6, places=4)
        later = caption_words_in_window(spoken, 0.8, 1.6)
        self.assertEqual([word['text'] for word in later], ['next'])
        self.assertAlmostEqual(later[0]['start'], 0.0, places=4)
        self.assertAlmostEqual(later[0]['end'], 0.8, places=4)
        fitted = align_caption_tokens('你好', spoken, 0.0, 1.0)
        self.assertEqual([word['text'] for word in fitted], ['你', '好'])
        self.assertGreaterEqual(fitted[0]['start'], 0.0)
        self.assertLessEqual(fitted[-1]['end'], 0.9)

    def test_real_word_boundaries_keep_the_pause(self):
        spoken = [
            {'text': '你', 'start': 0.10, 'end': 0.40},
            {'text': '好', 'start': 2.00, 'end': 2.30},
        ]
        fitted = align_caption_tokens('你好', spoken, 0.0, 3.0)
        self.assertEqual(fitted, [
            {'text': '你', 'start': 0.1, 'end': 0.4},
            {'text': '好', 'start': 2.0, 'end': 2.3},
        ])
        # The silence between the two Edge words is 1.60s. Spreading tokens
        # across the first-to-last envelope would start 好 at 1.20 and shrink
        # that gap to 0.80s, with no empty time left between the tokens.
        spoken_gap = spoken[1]['start'] - spoken[0]['end']
        kept_gap = fitted[1]['start'] - fitted[0]['end']
        self.assertAlmostEqual(spoken_gap, 1.6, places=4)
        self.assertAlmostEqual(kept_gap, spoken_gap, places=4)
        self.assertGreater(kept_gap, 1.0)

    def test_cjk_characters_share_a_word_but_not_the_pause_after_it(self):
        spoken = [
            {'text': '准备', 'start': 0.30, 'end': 0.70},
            {'text': '出发', 'start': 0.80, 'end': 1.20},
        ]
        fitted = align_caption_tokens('准备出发', spoken, 0.0, 1.5)
        self.assertEqual([word['text'] for word in fitted], ['准', '备', '出', '发'])
        self.assertAlmostEqual(fitted[0]['start'], 0.30, places=4)
        self.assertAlmostEqual(fitted[1]['end'], 0.70, places=4)
        self.assertAlmostEqual(fitted[2]['start'], 0.80, places=4)
        self.assertAlmostEqual(fitted[3]['end'], 1.20, places=4)
        self.assertAlmostEqual(fitted[2]['start'] - fitted[1]['end'], 0.10, places=4)

    def test_case_and_punctuation_do_not_fill_the_pause(self):
        spoken = [
            {'text': 'Hello', 'start': 0.20, 'end': 0.50},
            {'text': 'there', 'start': 1.20, 'end': 1.60},
        ]
        fitted = align_caption_tokens('Hello, THERE', spoken, 0.0, 2.0)
        self.assertEqual([word['text'] for word in fitted], ['Hello', ',', 'THERE'])
        self.assertAlmostEqual(fitted[0]['start'], 0.20, places=4)
        self.assertLessEqual(fitted[1]['end'], 0.50)
        self.assertAlmostEqual(fitted[2]['start'], 1.20, places=4)
        self.assertAlmostEqual(fitted[2]['end'], 1.60, places=4)
        self.assertGreaterEqual(fitted[2]['start'] - fitted[1]['end'], 0.70)

    def test_unmatched_tokens_stay_inside_real_words(self):
        spoken = [
            {'text': 'Alpha', 'start': 0.0, 'end': 0.3},
            {'text': 'Beta', 'start': 2.0, 'end': 2.4},
        ]
        fitted = align_caption_tokens('你好', spoken, 0.0, 3.0)
        self.assertEqual([word['text'] for word in fitted], ['你', '好'])
        self.assertAlmostEqual(fitted[0]['start'], 0.0, places=4)
        self.assertAlmostEqual(fitted[0]['end'], 0.3, places=4)
        self.assertAlmostEqual(fitted[1]['start'], 2.0, places=4)
        self.assertAlmostEqual(fitted[1]['end'], 2.4, places=4)
        self.assertAlmostEqual(fitted[1]['start'] - fitted[0]['end'], 1.7, places=4)

    def test_chunk_does_not_take_the_next_chunks_word(self):
        spoken = [
            {'text': 'one', 'start': 0.25, 'end': 0.50},
            {'text': 'two', 'start': 1.0, 'end': 2.0},
        ]
        first = align_caption_tokens('one', spoken, 0.0, 1.5)
        self.assertEqual([word['text'] for word in first], ['one'])
        self.assertAlmostEqual(first[0]['start'], 0.25, places=4)
        self.assertAlmostEqual(first[0]['end'], 0.50, places=4)
        second = align_caption_tokens('two', spoken, 1.5, 3.0)
        self.assertEqual([word['text'] for word in second], ['two'])
        self.assertAlmostEqual(second[0]['start'], -0.5, places=4)
        self.assertAlmostEqual(second[0]['end'], 0.5, places=4)

    def test_stream_collects_word_boundary_events(self):
        class Communicate:
            def __init__(self, text, voice, rate='+0%', boundary='SentenceBoundary'):
                if boundary != 'WordBoundary':
                    raise AssertionError(boundary)

            async def stream(self):
                yield {'type': 'audio', 'data': b'ID3' + bytes(180)}
                yield {'type': 'WordBoundary', 'offset': 5_000_000, 'duration': 3_000_000, 'text': 'Hello'}

            async def save(self, path):
                raise AssertionError(path)

        module = mock.Mock()
        module.Communicate = Communicate
        with tempfile.TemporaryDirectory() as directory:
            destination = Path(directory) / 'line.mp3'
            with mock.patch.dict(sys.modules, {'edge_tts': module}):
                words, _duration = write_edge_mp3('Hello', 'en-US-AndrewMultilingualNeural', '+14%', destination)
            self.assertEqual(words[0]['text'], 'Hello')
            self.assertAlmostEqual(words[0]['start'], 0.5, places=4)
            self.assertAlmostEqual(words[0]['end'], 0.8, places=4)
            self.assertGreaterEqual(destination.stat().st_size, 128)

    def test_stream_keeps_audio_when_word_events_are_missing(self):
        class Communicate:
            def __init__(self, text, voice, rate='+0%', boundary='SentenceBoundary'):
                self.boundary = boundary

            async def stream(self):
                if self.boundary != 'WordBoundary':
                    raise AssertionError(self.boundary)
                yield {'type': 'audio', 'data': b'ID3' + bytes(200)}

            async def save(self, path):
                raise AssertionError(path)

        module = mock.Mock()
        module.Communicate = Communicate
        with tempfile.TemporaryDirectory() as directory:
            destination = Path(directory) / 'line.mp3'
            with mock.patch.dict(sys.modules, {'edge_tts': module}):
                words, _duration = write_edge_mp3('你好', 'zh-CN-YunxiNeural', '+12%', destination)
            self.assertEqual(words, [])
            self.assertGreaterEqual(destination.stat().st_size, 128)

    def test_stream_failure_falls_back_to_save(self):
        class Communicate:
            def __init__(self, text, voice, rate='+0%', boundary='SentenceBoundary'):
                self.boundary = boundary
                self.saved = False

            async def stream(self):
                raise RuntimeError('metadata down')
                yield {}

            async def save(self, path):
                self.saved = True
                Path(path).write_bytes(b'ID3' + bytes(300))

        module = mock.Mock()
        module.Communicate = Communicate
        with tempfile.TemporaryDirectory() as directory:
            destination = Path(directory) / 'line.mp3'
            with mock.patch.dict(sys.modules, {'edge_tts': module}):
                words, _duration = write_edge_mp3('你好', 'zh-CN-YunxiNeural', '+12%', destination)
            self.assertEqual(words, [])
            self.assertGreaterEqual(destination.stat().st_size, 128)

    def test_sidecar_uses_boundaries_when_present_and_weights_when_absent(self):
        with tempfile.TemporaryDirectory() as directory:
            audio = Path(directory) / 'line.wav'
            _pcm_wav(audio, 1.0)
            edged = publish_word_timings(
                audio, text='你好', voice='zh-CN-YunxiNeural', language='zh', audio_rel='media/tts/line.wav',
                fresh_words=[{'text': '你好', 'start': 0.2, 'end': 0.8}], fresh_source='edge-word-boundary',
                raw_duration=1.2, rate='+12%',
            )
            self.assertIsNotNone(edged)
            self.assertEqual(edged['source'], 'edge-word-boundary')
            self.assertEqual(edged['words'][0]['text'], '你好')
            self.assertLessEqual(edged['words'][-1]['end'], 1.0)
            token = publish_word_timings(
                audio, text='你好', voice='zh-CN-YunxiNeural', language='zh', audio_rel='media/tts/line.wav',
                fresh_words=[], rate='+12%',
            )
            self.assertEqual(token['source'], 'token-weight')
            self.assertEqual([word['text'] for word in token['words']], ['你', '好'])
            self.assertTrue(word_timing_sidecar(audio).is_file())

    def test_garbage_wav_still_gets_a_sidecar(self):
        with tempfile.TemporaryDirectory() as directory:
            audio = Path(directory) / 'line.wav'
            audio.write_bytes(b'1' * 4096)
            payload = publish_word_timings(
                audio, text='准备出发。', voice='zh-CN-YunyangNeural', language='zh',
                audio_rel='media/tts/line.wav', fresh_words=None,
            )
            self.assertEqual(payload['source'], 'token-weight')
            self.assertTrue(payload['words'])


class EdgeManifestTimingTests(unittest.TestCase):
    def setUp(self):
        self._tts_env = os.environ.pop('SOUNDBOOK_TTS_ENGINE', None)

    def tearDown(self):
        if self._tts_env is None:
            os.environ.pop('SOUNDBOOK_TTS_ENGINE', None)
        else:
            os.environ['SOUNDBOOK_TTS_ENGINE'] = self._tts_env

    def _convert(self, source, destination, speaker=''):
        self.assertTrue(Path(source).is_file())
        _pcm_wav(destination, 1.0)

    def test_old_manifest_fields_survive_and_word_sidecar_is_added(self):
        def fake_write(text, voice, rate, destination):
            destination.write_bytes(b'ID3' + bytes(220))
            return (
                [{'text': '准备', 'offset': 1_000_000, 'duration': 2_000_000}],
                1.2,
            )

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manifest = root / 'manifest.json'
            manifest.write_text(json.dumps({
                'tts_engine': 'edge', 'language': 'zh', 'episode_title': '旧清单',
                'audio_tracks': [
                    {'file': 'media/bed.wav', 'loop': True, 'volume': 0.21, 'role': 'bgm'},
                    {
                        'tts_text': '准备出发。', 'tts_voice': 'Junhao', 'speaker': '陈工',
                        'scene_number': 3, 'caption_text': '准备出发。',
                    },
                ],
            }, ensure_ascii=False), encoding='utf-8')
            original = Path.cwd()
            try:
                os.chdir(root)
                with mock.patch('renderer.synthesize.write_edge_mp3', side_effect=fake_write), \
                     mock.patch('renderer.synthesize.convert_speech_wav', side_effect=self._convert), \
                     mock.patch('renderer.synthesize.edge_voice_names', side_effect=AssertionError('catalog')):
                    synthesize(manifest)
            finally:
                os.chdir(original)
            linked = json.loads(manifest.read_text(encoding='utf-8'))
            bed, speech = linked['audio_tracks']
            self.assertEqual(bed['file'], 'media/bed.wav')
            self.assertEqual(bed['volume'], 0.21)
            self.assertTrue(bed['loop'])
            self.assertNotIn('word_timings', bed)
            self.assertEqual(speech['scene_number'], 3)
            self.assertEqual(speech['caption_text'], '准备出发。')
            self.assertEqual(speech['speaker'], '陈工')
            self.assertEqual(speech['role'], 'speech')
            self.assertTrue(str(speech['word_timings_file']).endswith('.words.json'))
            self.assertTrue(str(speech['file']).startswith('media/tts/line-'))
            # The mocked stream returned a boundary-shaped dict, not {text,start,end},
            # so the sidecar must fall back instead of crashing the wav.
            sidecar = json.loads((root / speech['word_timings_file']).read_text(encoding='utf-8'))
            self.assertEqual(sidecar['source'], 'token-weight')
            self.assertTrue((root / speech['file']).is_file())
            self.assertGreaterEqual((root / speech['file']).stat().st_size, 4096)

    def test_real_boundaries_are_stored_without_a_second_save(self):
        def fake_write(text, voice, rate, destination):
            destination.write_bytes(b'ID3' + bytes(220))
            return (
                [
                    {'text': '准备', 'start': 0.1, 'end': 0.4},
                    {'text': '出发', 'start': 0.4, 'end': 0.9},
                ],
                1.15,
            )

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manifest = root / 'manifest.json'
            manifest.write_text(json.dumps({
                'tts_engine': 'edge', 'language': 'zh',
                'audio_tracks': [{'tts_text': '准备出发。', 'tts_voice': 'Junhao', 'speaker': '陈工'}],
            }), encoding='utf-8')
            original = Path.cwd()
            try:
                os.chdir(root)
                with mock.patch('renderer.synthesize.write_edge_mp3', side_effect=fake_write), \
                     mock.patch('renderer.synthesize.convert_speech_wav', side_effect=self._convert), \
                     mock.patch('renderer.synthesize.edge_voice_names', side_effect=AssertionError('catalog')):
                    synthesize(manifest)
            finally:
                os.chdir(original)
            linked = json.loads(manifest.read_text(encoding='utf-8'))
            speech = linked['audio_tracks'][0]
            sidecar = json.loads((root / speech['word_timings_file']).read_text(encoding='utf-8'))
        self.assertEqual(sidecar['source'], 'edge-word-boundary')
        self.assertEqual(sidecar['voice'], 'zh-CN-YunxiNeural')
        self.assertEqual([word['text'] for word in sidecar['words']], ['准备', '出发'])
        self.assertLessEqual(sidecar['words'][-1]['end'], 1.0)

    def test_catalog_downgrades_nathan_and_ava_before_synthesis(self):
        seen = []

        def fake_write(text, voice, rate, destination):
            seen.append(voice)
            destination.write_bytes(b'ID3' + bytes(180))
            return [], None

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manifest = root / 'manifest.json'
            manifest.write_text(json.dumps({
                'tts_engine': 'edge', 'language': 'en',
                'audio_tracks': [
                    {'tts_text': 'Hello there.', 'tts_voice': 'Nathan'},
                    {'tts_text': 'Good night.', 'tts_voice': 'Ava'},
                ],
            }), encoding='utf-8')
            original = Path.cwd()
            try:
                os.chdir(root)
                with mock.patch('renderer.synthesize.edge_voice_names', return_value={
                    'en-US-AndrewNeural', 'en-US-AriaNeural', 'en-US-BrianNeural', 'en-US-JennyNeural',
                }), mock.patch('renderer.synthesize.write_edge_mp3', side_effect=fake_write), \
                     mock.patch('renderer.synthesize.convert_speech_wav', side_effect=self._convert):
                    synthesize(manifest)
            finally:
                os.chdir(original)
        self.assertEqual(seen, ['en-US-AndrewNeural', 'en-US-AriaNeural'])

    def test_unsupported_multilingual_voice_is_retried_as_the_classic_voice(self):
        seen = []

        def fake_write(text, voice, rate, destination):
            seen.append(voice)
            if 'Multilingual' in voice:
                raise RuntimeError(f'invalid voice {voice}')
            destination.write_bytes(b'ID3' + bytes(180))
            return [], None

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manifest = root / 'manifest.json'
            manifest.write_text(json.dumps({
                'tts_engine': 'edge', 'language': 'en',
                'audio_tracks': [{'tts_text': 'Hello there.', 'tts_voice': 'Nathan'}],
            }), encoding='utf-8')
            original = Path.cwd()
            try:
                os.chdir(root)
                with mock.patch('renderer.synthesize.edge_voice_names', return_value=None), \
                     mock.patch('renderer.synthesize.write_edge_mp3', side_effect=fake_write), \
                     mock.patch('renderer.synthesize.convert_speech_wav', side_effect=self._convert), \
                     mock.patch('renderer.synthesize.time.sleep'):
                    synthesize(manifest)
            finally:
                os.chdir(original)
            linked = json.loads(manifest.read_text(encoding='utf-8'))
        self.assertEqual(seen, ['en-US-AndrewMultilingualNeural'] * 3 + ['en-US-AndrewNeural'])
        voice = resolve_edge_voice('Nathan', 'en', '', {'en-US-AndrewNeural'})
        expected = root / 'media' / 'tts' / f"line-{speech_cache_id('edge:en', voice, 'Hello there.')}.wav"
        self.assertEqual(Path(linked['audio_tracks'][0]['file']), expected.relative_to(root))

    def test_no_audio_received_falls_back_and_keeps_the_edge_error(self):
        try:
            from edge_tts.exceptions import NoAudioReceived
        except ImportError:
            class NoAudioReceived(Exception):
                pass

        seen = []
        real_message = 'No audio was received. Please verify that your parameters are correct.'

        def fake_write(text, voice, rate, destination):
            seen.append(voice)
            if voice == 'en-US-AndrewMultilingualNeural':
                raise NoAudioReceived(real_message)
            if voice == 'en-US-AvaMultilingualNeural':
                raise RuntimeError(real_message)
            destination.write_bytes(b'ID3' + bytes(180))
            return [], None

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manifest = root / 'manifest.json'
            manifest.write_text(json.dumps({
                'tts_engine': 'edge', 'language': 'en',
                'audio_tracks': [
                    {'tts_text': 'Hello there.', 'tts_voice': 'Nathan'},
                    {'tts_text': 'Good night.', 'tts_voice': 'Ava'},
                ],
            }), encoding='utf-8')
            original = Path.cwd()
            try:
                os.chdir(root)
                with mock.patch('renderer.synthesize.edge_voice_names', return_value=None), \
                     mock.patch('renderer.synthesize.write_edge_mp3', side_effect=fake_write), \
                     mock.patch('renderer.synthesize.convert_speech_wav', side_effect=self._convert), \
                     mock.patch('renderer.synthesize.time.sleep'):
                    synthesize(manifest)
            finally:
                os.chdir(original)
            linked = json.loads(manifest.read_text(encoding='utf-8'))
        self.assertEqual(seen, [
            'en-US-AndrewMultilingualNeural', 'en-US-AndrewMultilingualNeural', 'en-US-AndrewMultilingualNeural',
            'en-US-AndrewNeural',
            'en-US-AvaMultilingualNeural', 'en-US-AvaMultilingualNeural', 'en-US-AvaMultilingualNeural',
            'en-US-AriaNeural',
        ])
        self.assertEqual(type(NoAudioReceived('x')).__name__, 'NoAudioReceived')
        andrew = resolve_edge_voice('Nathan', 'en', '', {'en-US-AndrewNeural'})
        aria = resolve_edge_voice('Ava', 'en', '', {'en-US-AriaNeural'})
        hello = root / 'media' / 'tts' / f"line-{speech_cache_id('edge:en', andrew, 'Hello there.')}.wav"
        night = root / 'media' / 'tts' / f"line-{speech_cache_id('edge:en', aria, 'Good night.')}.wav"
        self.assertEqual(Path(linked['audio_tracks'][0]['file']), hello.relative_to(root))
        self.assertEqual(Path(linked['audio_tracks'][1]['file']), night.relative_to(root))

        def always_silent(text, voice, rate, destination):
            raise NoAudioReceived(real_message)

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manifest = root / 'manifest.json'
            manifest.write_text(json.dumps({
                'tts_engine': 'edge', 'language': 'en',
                'audio_tracks': [{'tts_text': 'Hello there.', 'tts_voice': 'Nathan'}],
            }), encoding='utf-8')
            original = Path.cwd()
            try:
                os.chdir(root)
                with mock.patch('renderer.synthesize.edge_voice_names', return_value=None), \
                     mock.patch('renderer.synthesize.write_edge_mp3', side_effect=always_silent), \
                     mock.patch('renderer.synthesize.convert_speech_wav', side_effect=self._convert), \
                     mock.patch('renderer.synthesize.time.sleep'), \
                     self.assertRaises(RuntimeError) as caught:
                    synthesize(manifest)
            finally:
                os.chdir(original)
        message = str(caught.exception)
        self.assertIn('NoAudioReceived', message)
        self.assertIn('No audio was received', message)
        self.assertIn('original:', message)

    def test_stream_no_audio_received_is_not_replaced_by_save(self):
        try:
            from edge_tts.exceptions import NoAudioReceived
        except ImportError:
            class NoAudioReceived(Exception):
                pass

        saved = []

        class Communicate:
            def __init__(self, text, voice, rate='+0%', boundary='SentenceBoundary'):
                self.boundary = boundary

            async def stream(self):
                raise NoAudioReceived('No audio was received. Please verify that your parameters are correct.')
                yield {}

            async def save(self, path):
                saved.append(path)
                Path(path).write_bytes(b'ID3' + bytes(180))

        module = mock.Mock()
        module.Communicate = Communicate
        with tempfile.TemporaryDirectory() as directory:
            destination = Path(directory) / 'line.mp3'
            with mock.patch.dict(sys.modules, {'edge_tts': module}):
                with self.assertRaises(NoAudioReceived) as caught:
                    write_edge_mp3('Hello there.', 'en-US-AndrewMultilingualNeural', '+14%', destination)
        self.assertIn('No audio was received', str(caught.exception))
        self.assertEqual(type(caught.exception).__name__, 'NoAudioReceived')
        self.assertEqual(saved, [])

    def test_stream_connection_closed_before_audio_is_not_replaced_by_save(self):
        class ConnectionClosedBeforeAudio(Exception):
            pass

        saved = []

        class Communicate:
            def __init__(self, text, voice, rate='+0%', boundary='SentenceBoundary'):
                self.boundary = boundary

            async def stream(self):
                raise ConnectionClosedBeforeAudio(
                    'The service closed the connection before sending any audio (close code 1006, received: turn.start, response).'
                )
                yield {}

            async def save(self, path):
                saved.append(path)
                Path(path).write_bytes(b'ID3' + bytes(180))

        module = mock.Mock()
        module.Communicate = Communicate
        with tempfile.TemporaryDirectory() as directory:
            destination = Path(directory) / 'line.mp3'
            with mock.patch.dict(sys.modules, {'edge_tts': module}):
                with self.assertRaises(ConnectionClosedBeforeAudio):
                    write_edge_mp3('Hello there.', 'en-US-AvaMultilingualNeural', '+14%', destination)
        self.assertEqual(saved, [])

    def test_connection_closed_falls_back_through_chain_and_remembers_degraded_voice(self):
        class ConnectionClosedBeforeAudio(Exception):
            pass

        seen = []
        drop_message = (
            'The service closed the connection before sending any audio (close code 1006, received: turn.start, response).'
        )

        def fake_write(text, voice, rate, destination):
            seen.append((text, voice))
            if voice in {'en-US-AvaMultilingualNeural', 'en-US-AriaNeural'}:
                raise ConnectionClosedBeforeAudio(drop_message)
            destination.write_bytes(b'ID3' + bytes(180))
            return [], None

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manifest = root / 'manifest.json'
            manifest.write_text(json.dumps({
                'tts_engine': 'edge', 'language': 'en',
                'audio_tracks': [
                    {'tts_text': 'Line one.', 'tts_voice': 'Ava'},
                    {'tts_text': 'Line two.', 'tts_voice': 'Ava'},
                ],
            }), encoding='utf-8')
            original = Path.cwd()
            try:
                os.chdir(root)
                with mock.patch('renderer.synthesize.edge_voice_names', return_value=None), \
                     mock.patch('renderer.synthesize.write_edge_mp3', side_effect=fake_write), \
                     mock.patch('renderer.synthesize.convert_speech_wav', side_effect=self._convert), \
                     mock.patch('renderer.synthesize.time.sleep'):
                    synthesize(manifest)
            finally:
                os.chdir(original)
            linked = json.loads(manifest.read_text(encoding='utf-8'))

        self.assertEqual(seen, [
            ('Line one.', 'en-US-AvaMultilingualNeural'),
            ('Line one.', 'en-US-AvaMultilingualNeural'),
            ('Line one.', 'en-US-AvaMultilingualNeural'),
            ('Line one.', 'en-US-AriaNeural'),
            ('Line one.', 'en-US-AriaNeural'),
            ('Line one.', 'en-US-AriaNeural'),
            ('Line one.', 'en-US-AvaNeural'),
            ('Line two.', 'en-US-AvaNeural'),
        ])
        expected_one = root / 'media' / 'tts' / f"line-{speech_cache_id('edge:en', 'en-US-AvaNeural', 'Line one.')}.wav"
        expected_two = root / 'media' / 'tts' / f"line-{speech_cache_id('edge:en', 'en-US-AvaNeural', 'Line two.')}.wav"
        self.assertEqual(Path(linked['audio_tracks'][0]['file']), expected_one.relative_to(root))
        self.assertEqual(Path(linked['audio_tracks'][1]['file']), expected_two.relative_to(root))


if __name__ == '__main__':
    unittest.main()
