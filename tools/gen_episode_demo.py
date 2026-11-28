#!/usr/bin/env python3
"""Build and render a ~3 minute four-scene demo episode.

Four generic manifests (corridor, med lab, command deck, observation bay)
share one story. Lines are voiced with edge-tts when the network is available.
Scenes are rendered separately and concatenated.

    python tools/gen_episode_demo.py
    python tools/gen_episode_demo.py --manifests-only
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import shutil
import subprocess
import sys
import tempfile
import wave
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

_spec = importlib.util.spec_from_file_location(
    'gen_generality_manifests', ROOT / 'tools' / 'gen_generality_manifests.py',
)
gg = importlib.util.module_from_spec(_spec)
assert _spec.loader is not None
_spec.loader.exec_module(gg)

from renderer.scene_layout import SceneLayoutSystem
from renderer.synthesize import synthesize_edge_file

OUT = ROOT / 'media' / 'm6_3d' / 'episode_demo'
FPS = 24
VOICES = {
    'linlan': 'zh-CN-XiaoxiaoNeural',
    'chen': 'zh-CN-YunxiNeural',
    'director_zhou': 'zh-CN-YunyangNeural',
    'dr_su': 'zh-CN-XiaoyiNeural',
}
ROVER_MODEL = 'media/assets3d/atuo/atuo_rigged.glb'


def _wav_seconds(path: Path) -> float:
    with wave.open(str(path), 'rb') as handle:
        rate = handle.getframerate() or 24000
        return handle.getnframes() / rate


def _voice_line(audio_dir: Path, index: int, speaker: str, text: str) -> tuple[Path, float]:
    path = audio_dir / f'line_{index:02d}.wav'
    if path.is_file() and path.stat().st_size > 1000:
        return path, _wav_seconds(path)
    voice = VOICES.get(speaker, 'zh-CN-YunyangNeural')
    synthesize_edge_file(text, voice, '+0%', path, speaker=speaker)
    return path, _wav_seconds(path)


def _slate(scene: int, text: str, seconds: float = 1.5) -> dict:
    return gg.beat(
        f'slate_{scene}', scene, seconds,
        action='hold', importance=0.4, preferred_shot='establishing',
        description=text, text=text,
    )


_LINE_N = 0


def _line(scene: int, speaker: str, listener: str, text: str, *, emotion: str, listen: str,
          shot: str, action: str = 'talk', importance: float = 0.75, seconds: float = 4.0,
          prop_event: dict | None = None, audio: Path | None = None) -> dict:
    global _LINE_N
    _LINE_N += 1
    return gg.beat(
        f's{scene}_{_LINE_N:02d}_{shot}', scene, seconds,
        speaker=speaker, listener=listener, emotion=emotion, listener_emotion=listen,
        action=action, importance=importance, preferred_shot=shot,
        description=text, text=text,
        prop_event=prop_event,
        audio_file=audio.resolve().as_posix() if audio else None,
        voice_lead=0.28,
    )


def _doc(title: str, story: str, scene_type: str, lighting: str, cast: dict, beats: list[dict],
         props: dict | None = None, rover: dict | None = None, *,
         events: list[dict] | None = None) -> dict:
    doc = {
        'version': 1,
        'mode': 'generic',
        'renderer': 'godot3d',
        'language': 'zh',
        'title': title,
        'story': story,
        'width': 1280,
        'height': 720,
        'fps': FPS,
        'scene_type': scene_type,
        'lighting_profile': lighting,
        'enable_cutaways': False,
        # CinematicDirector keeps the authored dialogue coverage. Environment
        # events still drive lighting, screens and exterior animation.
        'dramatic_director': False,
        'performance_beats': True,
        'cast': cast,
        'beats': beats,
        'shots': beats,
    }
    if scene_type == 'corridor':
        doc['art_profile'] = {
            'id': 'retro_industrial_scifi',
            'modular_scene_assets': False,
        }
    if scene_type == 'observation_bay':
        doc['module_socket'] = True
    if events:
        doc['events'] = events
    if props:
        doc['props'] = props
    if rover:
        doc['rover'] = rover
    return doc


def build_acts(voice: bool) -> list[tuple[str, dict, float]]:
    solver = SceneLayoutSystem()
    corridor = solver.solve('corridor', lighting_profile='dim_corridor', validate=True)
    med = solver.solve('med_lab', lighting_profile='med_lab', validate=True)
    command = solver.solve('command_deck', lighting_profile='night_alert', validate=True)
    bay = solver.solve('observation_bay', lighting_profile='day_bay', module_socket=True, validate=True)
    audio_dir = OUT / 'audio'
    audio_dir.mkdir(parents=True, exist_ok=True)

    spoken: list[tuple[str, str, str]] = []

    def take(speaker: str, text: str) -> tuple[Path | None, float]:
        spoken.append((speaker, text, ''))
        index = len(spoken)
        if not voice:
            seconds = 0.85 + 0.16 * len(text)
            return None, seconds
        path, seconds = _voice_line(audio_dir, index, speaker, text)
        print(f'voiced {index:02d} {speaker} {seconds:.2f}s  {text}', flush=True)
        return path, seconds

    # ---- act 1 corridor
    c_lines = [
        ('director_zhou', 'linlan', '林岚，站住。', 'angry', 'worried', 'tracking'),
        ('director_zhou', 'linlan', '南侧阵列的信号断了这么久，你为什么不报？', 'angry', 'worried', 'over_the_shoulder'),
        ('linlan', 'director_zhou', '我在确认来源，周主任。不是故意压着。', 'worried', 'angry', 'close_up'),
        ('linlan', 'director_zhou', '丢包从凌晨三点开始，波形很干净，不像随机噪声。', 'worried', 'angry', 'medium'),
        ('director_zhou', 'linlan', '所以你一个人守在这条走廊里？', 'angry', 'worried', 'two_shot'),
        ('linlan', 'director_zhou', '医疗舱有人值守。我想先排除设备本身的故障。', 'worried', 'angry', 'over_the_shoulder'),
        ('director_zhou', 'linlan', '备用模块在苏医生手里。现在就去取。', 'angry', 'worried', 'medium'),
        ('linlan', 'director_zhou', '我叫上陈工，换完立刻回观测舱。', 'worried', 'angry', 'close_up'),
        ('director_zhou', 'linlan', '风暴比预报更近。别在外面耗时间。', 'angry', 'worried', 'two_shot'),
        ('linlan', 'director_zhou', '明白。我走北门。', 'neutral', 'angry', 'reaction'),
    ]
    c_audio = [take(row[0], row[2]) for row in c_lines]
    walk_s = max(4.2, gg.travel_frames(corridor, 'entry_threshold', 'center_a', 1.35) / FPS + 0.35)
    c_beats = [_slate(1, '第一场 · 昏暗走廊')]
    c_beats.append(gg.beat(
        'approach', 1, walk_s, speaker='director_zhou', listener='linlan',
        emotion='angry', listener_emotion='worried', action='walk', importance=0.7,
        preferred_shot='tracking', description='Zhou strides the dim corridor toward Linlan.',
    ))
    for row, (wav, secs) in zip(c_lines, c_audio):
        c_beats.append(_line(1, row[0], row[1], row[2], emotion=row[3], listen=row[4], shot=row[5],
                             seconds=max(3.4, secs + 0.85), audio=wav))
    c_beats.append(gg.beat('hold_c', 1, 1.1, action='hold', importance=0.4, preferred_shot='wide',
                           description='Hold on the corridor after the order.'))
    c_starts, c_total = gg.frame_starts(tuple(float(b['duration']) for b in c_beats))
    arrive = c_starts[1] + gg.shot_frames(walk_s) - 10
    c_cast = {
        'director_zhou': gg.actor(
            corridor, 'director_zhou', gait='heavy', height=1.80, start_anchor='entry_threshold',
            facing=[gg.face(0, 'linlan')],
            emotions=[gg.emotion(0, c_total, 'angry', 0.88)],
            moves=[gg.walk(c_starts[1], max(c_starts[1] + 12, arrive), 'center_a', 'urgent', ramp_s=0.55)],
        ),
        'linlan': gg.actor(
            corridor, 'linlan', gait='cautious', height=1.65, start_anchor='center_b',
            facing=[gg.face(0, 'director_zhou')],
            emotions=[gg.emotion(0, c_total, 'worried', 0.75)],
        ),
    }

    # ---- act 2 med lab
    m_lines = [
        ('dr_su', 'chen', '陈工，这块传感器的读数不对。', 'worried', 'neutral', 'two_shot', 'talk', None),
        ('dr_su', 'chen', '外壳完好，问题在校准。', 'confident', 'neutral', 'medium', 'inspect', 'inspect'),
        ('chen', 'dr_su', '晶振漂了，还是整块核心废了？', 'neutral', 'confident', 'over_the_shoulder', 'talk', None),
        ('dr_su', 'chen', '核心没坏。换上备件，链路就能回来。', 'confident', 'neutral', 'medium', 'talk', None),
        ('dr_su', 'chen', '拿去，换上这块备件。故障件留在台上。', 'confident', 'neutral', 'two_shot', 'handoff', 'handoff'),
        ('chen', 'dr_su', '我送到观测舱，林岚在窗口等。', 'neutral', 'confident', 'close_up', 'talk', None),
        ('dr_su', 'chen', '装好做一次全量自检，别跳过。', 'confident', 'neutral', 'over_the_shoulder', 'talk', None),
        ('chen', 'dr_su', '三分钟内给你结果。', 'neutral', 'confident', 'reaction', 'talk', None),
        ('dr_su', 'chen', '去吧。指挥台已经拉响警报。', 'worried', 'neutral', 'medium', 'talk', None),
    ]
    m_audio = [take(row[0], row[2]) for row in m_lines]
    m_beats = [_slate(2, '第二场 · 医疗舱')]
    for row, (wav, secs) in zip(m_lines, m_audio):
        m_beats.append(_line(
            2, row[0], row[1], row[2], emotion=row[3], listen=row[4], shot=row[5],
            action=row[6], seconds=max(3.6, secs + 0.9), audio=wav,
        ))
    m_starts, m_total = gg.frame_starts(tuple(float(b['duration']) for b in m_beats))
    handoff_i = next(i for i, item in enumerate(m_beats) if item['action'] == 'handoff')
    inspect_i = next(i for i, item in enumerate(m_beats) if item['action'] == 'inspect')
    handoff_start_m = m_starts[handoff_i] + 6
    contact_m = handoff_start_m + 10
    release_m = contact_m + 8
    handoff_end_m = min(m_starts[handoff_i] + gg.shot_frames(float(m_beats[handoff_i]['duration'])) - 4, release_m + 8)
    doc_x, doc_z = gg.anchor_xz(med, 'exam_doctor')
    handoff_spot = [round(doc_x - 0.92, 3), round(doc_z - 0.12, 3)]
    meet = [
        round((doc_x + handoff_spot[0]) * 0.5, 3),
        1.16,
        round((doc_z + handoff_spot[1]) * 0.5, 3),
    ]
    for item in m_beats:
        if item.get('action') == 'inspect':
            item['prop_event'] = {'prop_id': 'spare_sensor', 'event': 'inspect', 'position': gg.interaction_point(med, 'exam_doctor', 'exam_assistant', 0.42, 1.14)}
        if item.get('action') == 'handoff':
            item['prop_event'] = {'prop_id': 'spare_sensor', 'event': 'handoff', 'position': meet}
    step_to = m_starts[handoff_i] - 14
    step_from = max(m_starts[inspect_i] + 8, step_to - round(1.65 * FPS))
    m_cast = {
        'dr_su': gg.actor(
            med, 'dr_su', gait='feminine', height=1.62, start_anchor='exam_doctor',
            facing=[gg.face(0, 'chen')],
            emotions=[gg.emotion(0, m_total, 'confident', 0.8)],
        ),
        'chen': gg.actor(
            med, 'chen', gait='casual', height=1.76, start_anchor='exam_assistant',
            facing=[gg.face(0, 'dr_su')],
            emotions=[gg.emotion(0, m_total, 'neutral', 0.5)],
            moves=[{
                'from': step_from, 'to': step_to, 'points': [handoff_spot],
                'ramp_s': 0.42, 'gait': 'casual',
            }],
        ),
    }
    bed = gg.surface_rest(med, 'exam_bed_main_top')
    inspect_from = m_starts[inspect_i]
    inspect_to = m_starts[inspect_i + 1]
    m_props = {
        'faulty_sensor': {
            'kind': 'sensor', 'entity_role': 'faulty_sensor',
            'model': gg.require_asset(gg.SENSOR_MODEL),
            'surface': {**bed, 'pos': [round(bed['pos'][0] - 0.28, 3), round(bed['pos'][1] + 0.12, 3)], 'yaw_deg': 28.0},
            'timeline': [{'from': 0, 'to': m_total, 'action': 'surface'}],
        },
        'spare_sensor': {
            'kind': 'sensor', 'entity_role': 'spare_sensor',
            'model': gg.require_asset(gg.SENSOR_MODEL),
            'surface': bed,
            'timeline': [
                {'from': 0, 'to': inspect_from, 'action': 'held', 'actor': 'dr_su', 'side': 'right'},
                {'from': inspect_from, 'to': inspect_to, 'action': 'inspect', 'actor': 'dr_su', 'side': 'right'},
                {'from': inspect_to, 'to': handoff_start_m, 'action': 'held', 'actor': 'dr_su', 'side': 'right'},
                {
                    'from': handoff_start_m, 'to': handoff_end_m, 'action': 'handoff',
                    'from_actor': 'dr_su', 'to_actor': 'chen',
                    'giver_side': 'right', 'receiver_side': 'right',
                    'start_frame': handoff_start_m, 'contact_frame': contact_m,
                    'release_frame': release_m, 'end_frame': handoff_end_m - 1,
                    'height': 1.18,
                },
                {'from': handoff_end_m, 'to': m_total, 'action': 'held', 'actor': 'chen', 'side': 'right'},
            ],
        },
    }

    # ---- act 3 command
    k_lines = [
        ('director_zhou', 'dr_su', '红色警报。全员到指挥台。', 'angry', 'worried', 'medium'),
        ('dr_su', 'director_zhou', '生命维持稳定，战术窗口还有三分钟。', 'confident', 'angry', 'medium'),
        ('chen', 'director_zhou', '备用模块已经在路上，观测舱可以接上。', 'neutral', 'angry', 'over_the_shoulder'),
        ('director_zhou', 'chen', '风暴比预报早了四十分钟。', 'angry', 'worried', 'close_up'),
        ('dr_su', 'director_zhou', '窗外的云墙已经压到天线阵列。', 'worried', 'angry', 'two_shot'),
        ('director_zhou', 'dr_su', '优先恢复通信，其余系统维持最低功耗。', 'angry', 'worried', 'medium'),
        ('chen', 'director_zhou', '南侧还有一条能用的馈线。', 'neutral', 'angry', 'medium'),
        ('chen', 'director_zhou', '我去窗口位，装完立刻回报。', 'worried', 'angry', 'over_the_shoulder'),
        ('director_zhou', 'chen', '全员保持位置。我们撑过这一阵。', 'angry', 'worried', 'wide'),
    ]
    k_audio = [take(row[0], row[2]) for row in k_lines]
    k_walk = max(3.8, gg.travel_frames(command, 'entry_threshold', 'command_south', 1.15) / FPS + 0.3)
    k_beats = [_slate(3, '第三场 · 指挥中心')]
    k_beats.append(gg.beat(
        'enter', 3, k_walk, speaker='chen', listener='director_zhou',
        emotion='worried', action='walk', importance=0.8, preferred_shot='tracking',
        description='Chen reaches the holo-table under red alert.',
    ))
    for row, (wav, secs) in zip(k_lines, k_audio):
        k_beats.append(_line(3, row[0], row[1], row[2], emotion=row[3], listen=row[4], shot=row[5],
                             seconds=max(3.5, secs + 0.85), audio=wav, importance=0.82))
    k_starts, k_total = gg.frame_starts(tuple(float(b['duration']) for b in k_beats))
    for item in k_beats:
        if '云墙' in str(item.get('text', '')):
            item['environment_event'] = 'storm_approaching'
    k_arrive = k_starts[1] + gg.shot_frames(k_walk) - 8
    k_cast = {
        'director_zhou': gg.actor(
            command, 'director_zhou', gait='confident', height=1.80, start_anchor='command_north',
            facing=[gg.face(0, 'chen'), gg.face(k_starts[4], 'dr_su')],
            emotions=[gg.emotion(0, k_total, 'angry', 0.9)],
        ),
        'dr_su': gg.actor(
            command, 'dr_su', gait='feminine', height=1.62, start_anchor='command_west',
            facing=[gg.face(0, 'director_zhou')],
            emotions=[gg.emotion(0, k_total, 'worried', 0.7)],
        ),
        'chen': gg.actor(
            command, 'chen', gait='casual', height=1.76, start_anchor='entry_threshold',
            facing=[gg.face(0, 'director_zhou')],
            emotions=[gg.emotion(0, k_total, 'worried', 0.65)],
            moves=[gg.walk(k_starts[1] + 6, max(k_starts[1] + 18, k_arrive), 'command_south', 'casual', ramp_s=0.4)],
        ),
    }

    # ---- act 4 observation bay
    b_lines = [
        ('linlan', 'chen', '风暴来之前，得把它装好。', 'worried', 'neutral', 'medium', 'talk'),
        ('chen', 'linlan', '拿好，这是最后一个备件。', 'neutral', 'worried', 'two_shot', 'handoff'),
        ('linlan', 'chen', '放心，交给我。', 'confident', 'neutral', 'close_up', 'talk'),
        ('linlan', 'chen', '阿拓，对准南侧阵列，开始引导。', 'confident', 'neutral', 'medium', 'talk'),
        ('chen', 'linlan', '自检绿灯。链路在恢复。', 'neutral', 'confident', 'over_the_shoulder', 'talk'),
        ('chen', 'linlan', '信号回来了。阵列锁定。', 'confident', 'confident', 'medium', 'talk'),
        ('linlan', 'chen', '窗外的风暴还在压过来。', 'worried', 'neutral', 'close_up', 'talk'),
        ('linlan', 'chen', '窗口还在。我们撑过这场风暴。', 'confident', 'neutral', 'medium', 'talk'),
    ]
    b_audio = [take(row[0], row[2]) for row in b_lines]
    console = next(prop for prop in bay.props if prop.id == 'console_main')
    console_x, console_z = console.pos
    # Block the exchange beside the console so Linlan can turn and seat the
    # module in one motion.
    socket = [console_x + 0.2, console.size[1] + 0.02, console_z + 0.16]
    lin_spot = [round(socket[0] + 0.14, 3), round(socket[2] + 0.36, 3)]
    chen_spot = [round(lin_spot[0] + 0.93, 3), round(lin_spot[1] + 0.30, 3)]
    b_walk = 2.7
    b_beats = [_slate(4, '第四场 · 观测舱')]
    b_beats.append(_line(4, b_lines[0][0], b_lines[0][1], b_lines[0][2], emotion=b_lines[0][3], listen=b_lines[0][4],
                         shot=b_lines[0][5], seconds=max(3.6, b_audio[0][1] + 0.85), audio=b_audio[0][0]))
    b_beats.append(gg.beat(
        'chen_enter', 4, b_walk, speaker='chen', listener='linlan', emotion='neutral',
        action='walk', importance=0.7, preferred_shot='tracking',
        description='Chen approaches Linlan with the spare sensor.',
    ))
    for row, (wav, secs) in zip(b_lines[1:], b_audio[1:]):
        if '自检' in row[2]:
            b_beats.append(gg.beat(
                'seat_module', 4, 1.85, speaker='linlan', listener='chen',
                action='install_module', importance=0.85, preferred_shot='insert',
                description='Linlan seats the spare in the console.',
                prop_event={'prop_id': 'spare_sensor', 'event': 'install', 'position': socket},
                locked_camera={
                    'pos': [-1.45, 1.73, -2.95], 'pos_to': [-1.62, 1.68, -3.08],
                    'look_at': [-3.05, 0.96, -3.45], 'fov': 42,
                },
            ))
        b_beats.append(_line(4, row[0], row[1], row[2], emotion=row[3], listen=row[4], shot=row[5],
                             action=row[6], seconds=max(3.5, secs + 0.9), audio=wav))
    rover_i = next(i for i, item in enumerate(b_beats) if '阿拓' in str(item.get('text', '')))
    install_i = next(i for i, item in enumerate(b_beats) if item.get('id') == 'seat_module')
    b_starts, b_total = gg.frame_starts(tuple(float(b['duration']) for b in b_beats))
    green_i = next(i for i, item in enumerate(b_beats) if '自检' in str(item.get('text', '')))
    lock_line_i = next(i for i, item in enumerate(b_beats) if '阵列锁定' in str(item.get('text', '')))
    storm_line_i = next(i for i, item in enumerate(b_beats) if '风暴还在' in str(item.get('text', '')))
    handoff_bi = next(i for i, item in enumerate(b_beats) if item.get('action') == 'handoff')
    bay_meet = [round((lin_spot[0] + chen_spot[0]) * 0.5, 3), 1.16,
                round((lin_spot[1] + chen_spot[1]) * 0.5, 3)]
    b_beats[handoff_bi]['prop_event'] = {'prop_id': 'spare_sensor', 'event': 'handoff', 'position': bay_meet}
    b_beats[handoff_bi]['locked_camera'] = {
        'pos': [-2.36, 1.64, -1.07], 'pos_to': [-2.43, 1.60, -1.26],
        'look_at': [-2.48, 1.34, -3.08], 'fov': 46,
    }
    b_beats[handoff_bi + 1]['locked_camera'] = {
        'pos': [-1.30, 1.61, -3.38], 'pos_to': [-1.47, 1.57, -3.30],
        'look_at': [-2.95, 1.34, -3.24], 'fov': 47,
    }
    b_beats[handoff_bi + 1]['action'] = 'idle_neutral'
    b_beats[rover_i]['locked_camera'] = {
        'pos': [-0.72, 1.73, -3.20], 'pos_to': [-0.91, 1.70, -3.13],
        'look_at': [-2.70, 1.17, -2.99], 'fov': 54,
    }
    b_beats[rover_i]['action'] = 'idle_neutral'
    b_beats[green_i]['locked_camera'] = {
        'pos': [-3.52, 1.56, -1.83], 'pos_to': [-3.32, 1.52, -1.81],
        'look_at': [-2.04, 1.31, -2.93], 'fov': 46,
    }
    enter_i = next(i for i, item in enumerate(b_beats) if item.get('id') == 'chen_enter')
    enter_from = b_starts[enter_i] + 4
    enter_to = max(enter_from + 24, b_starts[handoff_bi] - 12)
    h0 = b_starts[handoff_bi]
    h1 = h0 + gg.shot_frames(float(b_beats[handoff_bi]['duration']))
    h_start = h0 + 4
    h_contact = h_start + 20
    h_release = h_contact + 12
    h_end = min(h1 - 4, h_release + 12)
    # Start aligning before the insert cut so the prop keeps its screen pose
    # as the reach takes over from the previous gesture.
    install_start = b_starts[install_i] - 3
    align = b_starts[install_i] + 13
    insert = align + 7
    lock = insert + 12
    online = b_starts[green_i] + 5
    withdraw = online + 12
    b_cast = {
        'linlan': gg.actor(
            bay, 'linlan', gait='confident', height=1.65, start_anchor='center_a',
            facing=[gg.face(0, 'chen'), {'from': h1 + 38, 'yaw_deg': 180.0},
                    gg.face(b_starts[lock_line_i], 'chen')],
            emotions=[
                gg.emotion(0, b_starts[handoff_bi], 'worried', 0.7),
                gg.emotion(b_starts[handoff_bi], b_total, 'confident', 0.75),
            ],
        ),
        'chen': gg.actor(
            bay, 'chen', gait='casual', height=1.76, start_anchor='entry_threshold',
            facing=[gg.face(0, 'linlan')],
            emotions=[gg.emotion(0, b_total, 'neutral', 0.55)],
            moves=[{
                'from': enter_from, 'to': enter_to, 'points': [chen_spot],
                'ramp_s': 0.48, 'gait': 'casual',
            }],
        ),
    }
    b_cast['linlan'].pop('start_anchor')
    b_cast['linlan']['start_pos'] = lin_spot
    b_cast['linlan']['yaw_deg'] = 76.0
    b_cast['chen'].pop('start_anchor')
    b_cast['chen']['start_pos'] = [-0.78, -1.53]
    b_cast['chen']['yaw_deg'] = -100.0
    b_cast['chen']['clips'] = [
        {'from': h0, 'to': h_end, 'clip': 'Mocap_Handoff_Offer', 'one_shot': True},
    ]
    b_cast['linlan']['clips'] = [
        {'from': h0, 'to': h_end, 'clip': 'Mocap_Handoff_Receive', 'one_shot': True},
        {'from': install_start, 'to': online, 'clip': 'pickup', 'one_shot': True},
    ]
    b_props = {
        'spare_sensor': {
            'kind': 'sensor', 'entity_role': 'spare_sensor',
            'model': gg.require_asset(gg.SENSOR_MODEL),
            'timeline': [
                {'from': 0, 'to': h_start, 'action': 'held', 'actor': 'chen', 'side': 'right'},
                {
                    'from': h_start, 'to': h_end, 'action': 'handoff',
                    'from_actor': 'chen', 'to_actor': 'linlan',
                    'giver_side': 'right', 'receiver_side': 'right',
                    'start_frame': h_start, 'contact_frame': h_contact,
                    'release_frame': h_release, 'end_frame': h_end - 1,
                },
                {'from': h_end, 'to': install_start, 'action': 'held', 'actor': 'linlan', 'side': 'right'},
                {
                    'from': install_start, 'to': withdraw, 'action': 'install_into_socket',
                    'actor': 'linlan', 'side': 'right',
                    'start_frame': install_start, 'align_frame': align,
                    'insert_frame': insert, 'lock_frame': lock,
                    'online_frame': online, 'withdraw_end_frame': withdraw,
                },
            ],
        },
    }
    rover_from = b_starts[rover_i] + 5
    rover_to = b_starts[install_i] - 6
    goal = (-1.14, -3.02)
    start = (0.55, -1.00)
    path = bay.find_path(start, goal) or [start, goal]
    rover = {
        'id': 'at1',
        'name': '阿拓',
        'model': gg.require_asset(ROVER_MODEL),
        'height_m': 0.95,
        'yaw_offset_deg': 0.0,
        'eye_offset': [0.0, 0.58, 0.05],
        'start': {'pos': [round(start[0], 3), round(start[1], 3)], 'yaw_deg': 180.0},
        'visibility': [{'from': 0, 'visible': False}, {'from': max(0, rover_from - 6), 'visible': True}],
        'moves': [{
            'from': rover_from,
            'to': max(rover_from + 12, rover_to),
            'points': [[round(p[0], 3), round(p[1], 3)] for p in path[1:]],
            'ramp_s': 0.45,
        }],
        'facing': [{'from': rover_to, 'target': 'linlan'}],
    }

    k_events = [
        {'type': 'red_alert', 'from': 0, 'to': k_total, 'intensity': 0.85, 'target': 'table'},
        {'type': 'storm_approaching', 'from': 0, 'to': k_total, 'intensity': 0.7, 'target': 'window'},
    ]
    b_events = [
        {'type': 'module_install', 'from': install_start, 'to': lock, 'intensity': 0.9, 'target': 'console'},
        {'type': 'array_restore', 'from': online, 'to': min(b_total, online + 48), 'intensity': 0.95, 'target': 'window'},
        {'type': 'storm_approaching', 'from': b_starts[storm_line_i], 'to': b_total, 'intensity': 0.8, 'target': 'window'},
    ]
    bay_doc = _doc(
        '观测舱', 'Linlan and Chen install the last spare as the storm arrives.',
        'observation_bay', 'day_bay', b_cast, b_beats, b_props, rover, events=b_events,
    )
    bay_doc['sound_events'] = [
        {'kind': 'module_install', 'frame': lock, 'volume': 0.4},
        {'kind': 'console_beep', 'frame': online, 'volume': 0.30},
    ]
    acts = [
        ('act1_corridor', _doc('昏暗走廊', 'Zhou confronts Linlan after the array drops.', 'corridor', 'dim_corridor', c_cast, c_beats), c_total / FPS),
        ('act2_medlab', _doc('医疗舱', 'Dr. Su hands Chen the spare sensor.', 'med_lab', 'med_lab', m_cast, m_beats, m_props), m_total / FPS),
        ('act3_command', _doc('指挥中心', 'Red alert briefing before the storm.', 'command_deck', 'night_alert', k_cast, k_beats, events=k_events), k_total / FPS),
        ('act4_bay', bay_doc, b_total / FPS),
    ]
    return acts


def write_manifests(acts: list[tuple[str, dict, float]], out_dir: Path = OUT) -> list[Path]:
    paths = []
    total = 0.0
    for name, doc, seconds in acts:
        folder = out_dir / name
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / 'manifest.json'
        path.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        cast = doc.get('cast') or {}
        models = {
            actor_id: spec.get('model')
            for actor_id, spec in cast.items()
            if isinstance(spec, dict)
        }
        print(
            f'wrote {path} ({seconds:.1f}s, {len(doc["beats"])} beats) '
            f'director={doc.get("dramatic_director")} art={(doc.get("art_profile") or {}).get("id")} '
            f'models={models}',
            flush=True,
        )
        total += seconds
        paths.append(path)
    report = {
        'production_core': 'gen_episode_demo -> prepare_stage3d -> render_episode3d -> godot3d/player',
        'special_tests_use_same_core': ['gen_retro_e_demo.py', 'gen_interaction_proof.py'],
        'acts': [
            {
                'act': name,
                'dramatic_director': doc['dramatic_director'],
                'art_profile': (doc.get('art_profile') or {}).get('id'),
                'models': {
                    actor_id: actor['model'] for actor_id, actor in doc['cast'].items()
                },
            }
            for name, doc, _ in acts
        ],
    }
    report_path = out_dir / 'pipeline_report.json'
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(f'wrote {report_path}', flush=True)
    print(f'episode target {total:.1f}s', flush=True)
    return paths


def _load_qc_report(path: Path) -> dict | None:
    try:
        report = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, json.JSONDecodeError):
        return None
    return report if isinstance(report, dict) else None


def _qc_reasons(report: dict | None) -> list[str]:
    if report is None:
        return ['qc_report.json is missing or unreadable']
    reasons: list[str] = []
    for check in report.get('checks') or []:
        if not isinstance(check, dict) or str(check.get('status') or '').upper() != 'FAIL':
            continue
        label = str(check.get('id') or 'check')
        issues = check.get('issues') or []
        messages = [
            str(issue.get('message') or '').strip()
            for issue in issues
            if isinstance(issue, dict) and str(issue.get('message') or '').strip()
        ]
        reasons.append(f"{label}: {'; '.join(messages) if messages else 'failed'}")
    if not reasons:
        summary = str(report.get('error') or report.get('reason') or '').strip()
        reasons.append(summary or f"QC status {str(report.get('status') or 'MISSING').upper()}")
    return reasons


def render_and_join(
    paths: list[Path],
    out_dir: Path = OUT,
    *,
    allow_warn: bool = False,
) -> Path:
    baseline = out_dir / 'episode_demo_baseline.mp4'
    current = out_dir / 'episode_demo.mp4'
    if current.is_file() and not baseline.is_file():
        shutil.copy2(current, baseline)
        print(f'kept baseline {baseline}', flush=True)
    videos = []
    failures: list[tuple[str, list[str]]] = []
    for path in paths:
        folder = path.parent
        name = folder.name + '.mp4'
        cmd = [
            sys.executable, str(ROOT / 'tools' / 'render_episode3d.py'),
            '--manifest', str(path),
            '--out-dir', str(folder),
            '--video-name', name,
        ]
        print('render', name, flush=True)
        completed = subprocess.run(cmd, cwd=ROOT, check=False)
        report = _load_qc_report(folder / 'qc_report.json')
        status = str((report or {}).get('status') or 'MISSING').strip().upper()
        if completed.returncode == 1 or status == 'FAIL':
            reasons = _qc_reasons(report)
            if completed.returncode == 1 and status != 'FAIL':
                reasons.insert(0, 'renderer returned exit 1')
            failures.append((folder.name, reasons))
            continue
        if completed.returncode not in (0, 2):
            failures.append((folder.name, [f'renderer returned exit {completed.returncode}', *_qc_reasons(report)]))
            continue
        if report is None or status not in ('PASS', 'WARN'):
            failures.append((folder.name, _qc_reasons(report)))
            continue
        if completed.returncode == 2 or status == 'WARN':
            warning = f'{folder.name}: QC WARN (exit {completed.returncode})'
            if not allow_warn:
                failures.append((folder.name, [warning, 'rerun with --allow-warn to join WARN acts']))
                continue
            print(f'WARNING: allowing {warning}', file=sys.stderr, flush=True)
        video = folder / name
        if not video.is_file():
            failures.append((folder.name, [f'missing render {video}']))
            continue
        videos.append(video)
    if failures:
        details = '\n'.join(
            f"- {act}: {' | '.join(reasons)}"
            for act, reasons in failures
        )
        raise SystemExit(f'episode join blocked by failed acts:\n{details}')
    return join_acts(videos, current)


def join_acts(videos: list[Path], final: Path) -> Path:
    from renderer.mux import ffmpeg_executable

    entries = []
    for video in videos:
        escaped = video.resolve().as_posix().replace("'", "'\\''")
        entries.append(f"file '{escaped}'\n")
    with tempfile.TemporaryDirectory(dir=final.parent, prefix='.episode-') as scratch:
        concat = Path(scratch) / 'concat.txt'
        pending = Path(scratch) / final.name
        concat.write_text(''.join(entries), encoding='utf-8')
        subprocess.run([
            ffmpeg_executable(), '-hide_banner', '-nostdin', '-loglevel', 'error',
            '-f', 'concat', '-safe', '0', '-i', str(concat),
            '-c:v', 'copy', '-c:a', 'aac', '-b:a', '192k', '-movflags', '+faststart',
            str(pending),
        ], check=True)
        pending.replace(final)
    print(f'joined {final}', flush=True)
    return final


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--manifests-only', action='store_true')
    parser.add_argument('--no-tts', action='store_true')
    parser.add_argument('--out-dir', type=Path, default=OUT)
    parser.add_argument('--allow-warn', action='store_true',
                        help='join acts with QC WARN status (FAIL is never allowed)')
    args = parser.parse_args()
    out_dir = args.out_dir.resolve()
    paths = write_manifests(build_acts(not args.no_tts), out_dir)
    if args.manifests_only:
        return
    render_and_join(paths, out_dir, allow_warn=args.allow_warn)


if __name__ == '__main__':
    main()
