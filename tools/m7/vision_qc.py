#!/usr/bin/env python3
"""Standalone M7 vision QC using an OpenAI-compatible multimodal endpoint.

The module deliberately has no import dependency on SoundBookCF.  It reads the
Worker ``.env`` first and fills missing values from the Studio ``.env``.
"""
from __future__ import annotations

import argparse
import base64
import io
import json
import math
import os
import re
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable, Iterable

ROOT = Path(__file__).resolve().parents[2]
WORKER_ENV = ROOT / '.env'
STUDIO_ENV = Path(r'D:\wordk\动态漫\SoundBookCF\studio_app\.env')
DEFAULT_BASE_URL = 'https://modelhub.hero-30b.workers.dev/v1'
DEFAULT_MODEL = 'auto/multimodal-free'
DEFAULT_RPM = 1000
DEFAULT_TPM = 80000
IMAGE_TOKEN_ESTIMATE = 256

ARTISTIC_RUBRIC: dict[str, int] = {
    'character_design': 15,
    'style_consistency': 10,
    'set_design': 15,
    'materials_color': 10,
    'lighting': 15,
    'cinematography': 15,
    'performance': 15,
    'visual_storytelling': 5,
}
DIMENSION_DEFECT_TAGS: dict[str, tuple[str, ...]] = {
    'character_design': ('character_ugly',),
    'style_consistency': ('materials_messy',),
    'set_design': ('set_empty',),
    'materials_color': ('materials_messy',),
    'lighting': ('lighting_fail',),
    'cinematography': ('framing_fail',),
    'performance': ('motion_fail', 'interaction_fail'),
    'visual_storytelling': ('narrative_fail',),
}
KNOWN_DEFECT_TAGS = {
    tag for tags in DIMENSION_DEFECT_TAGS.values() for tag in tags
}
NARRATIVE_WEIGHTS: dict[str, int] = {
    'action': 25,
    'relationships': 15,
    'key_prop_transfer': 25,
    'causality': 20,
    'emotions': 15,
}
ARTISTIC_WEIGHTS = ARTISTIC_RUBRIC


class VLMUnavailable(RuntimeError):
    """The configured VLM cannot be called, normally because no key exists."""


class VLMRequestError(RuntimeError):
    """The VLM endpoint was available but all attempts failed."""


def _dotenv_values(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    try:
        lines = path.read_text(encoding='utf-8-sig').splitlines()
    except OSError:
        return values
    for raw in lines:
        line = raw.strip()
        if not line or line.startswith('#'):
            continue
        if line.startswith('export '):
            line = line[7:].lstrip()
        if '=' not in line:
            continue
        key, value = line.split('=', 1)
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ('"', "'"):
            value = value[1:-1]
        if key:
            values[key] = value
    return values


def load_qc_environment() -> dict[str, str]:
    """Return effective QC settings without mutating ``os.environ``."""
    values = _dotenv_values(STUDIO_ENV)
    values.update(_dotenv_values(WORKER_ENV))
    values.update({key: value for key, value in os.environ.items() if value is not None})
    return values


def _split_keys(value: str) -> list[str]:
    return [part.strip() for part in re.split(r'[,;\s]+', value or '') if part.strip()]


def effective_api_keys(env: dict[str, str] | None = None) -> list[str]:
    values = env or load_qc_environment()
    key = (values.get('MODELHUB_API_KEY') or '').strip()
    return [key] if key else []


def estimate_vision_tokens(text: str, image_count: int, max_tokens: int = 900) -> int:
    text_tokens = max(1, (len(text or '') + 3) // 4)
    return text_tokens + max(0, int(image_count)) * IMAGE_TOKEN_ESTIMATE + max(1, int(max_tokens))


class _ExclusiveFileLock:
    """Small cross-platform lock-file primitive used only around state updates."""

    def __init__(self, path: Path, timeout: float = 30.0, stale_after: float = 120.0) -> None:
        self.path = path
        self.timeout = timeout
        self.stale_after = stale_after
        self.fd: int | None = None

    def __enter__(self) -> '_ExclusiveFileLock':
        self.path.parent.mkdir(parents=True, exist_ok=True)
        deadline = time.monotonic() + self.timeout
        while True:
            try:
                self.fd = os.open(str(self.path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                os.write(self.fd, f'{os.getpid()} {time.time()}'.encode('ascii'))
                return self
            except FileExistsError:
                try:
                    stale = time.time() - self.path.stat().st_mtime > self.stale_after
                except OSError:
                    stale = False
                if stale:
                    try:
                        self.path.unlink()
                    except OSError:
                        pass
                    continue
                if time.monotonic() >= deadline:
                    raise TimeoutError(f'timed out waiting for rate limiter lock {self.path}')
                time.sleep(0.05)

    def __exit__(self, *_exc: object) -> None:
        if self.fd is not None:
            try:
                os.close(self.fd)
            except OSError:
                pass
            self.fd = None
        try:
            self.path.unlink()
        except OSError:
            pass


class SharedFileRateLimiter:
    """Cross-process fixed-window RPM/TPM limiter backed by a JSON file."""

    def __init__(
        self,
        state_path: Path | str,
        rpm: int = DEFAULT_RPM,
        tpm: int = DEFAULT_TPM,
        *,
        window_seconds: float = 60.0,
        clock: Callable[[], float] = time.time,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.state_path = Path(state_path)
        self.lock_path = self.state_path.with_suffix(self.state_path.suffix + '.lock')
        self.rpm = max(1, int(rpm))
        self.tpm = max(1, int(tpm))
        self.window_seconds = float(window_seconds)
        self.clock = clock
        self.sleep = sleep
        self._thread_lock = threading.Lock()

    def _read(self) -> dict[str, float | int]:
        try:
            payload = json.loads(self.state_path.read_text(encoding='utf-8'))
            return {
                'window_start': float(payload.get('window_start') or 0.0),
                'requests': int(payload.get('requests') or 0),
                'tokens': int(payload.get('tokens') or 0),
                'last_request': float(payload.get('last_request') or 0.0),
            }
        except (OSError, ValueError, TypeError, json.JSONDecodeError):
            return {'window_start': 0.0, 'requests': 0, 'tokens': 0, 'last_request': 0.0}

    def _write(self, state: dict[str, float | int]) -> None:
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        temp = self.state_path.with_name(
            f'.{self.state_path.name}.{os.getpid()}.{threading.get_ident()}.tmp'
        )
        temp.write_text(json.dumps(state, separators=(',', ':')), encoding='utf-8')
        temp.replace(self.state_path)

    def acquire(self, estimated_tokens: int) -> float:
        need = max(1, int(estimated_tokens))
        if need > self.tpm:
            raise ValueError(f'estimated request ({need} tokens) exceeds TPM limit {self.tpm}')
        waited = 0.0
        while True:
            wait_for = 0.0
            with self._thread_lock:
                with _ExclusiveFileLock(self.lock_path):
                    now = self.clock()
                    state = self._read()
                    start = float(state['window_start'])
                    if start <= 0 or now - start >= self.window_seconds:
                        state = {
                            'window_start': now,
                            'requests': 0,
                            'tokens': 0,
                            'last_request': float(state.get('last_request') or 0.0),
                        }
                        start = now
                    last_request = float(state.get('last_request') or 0.0)
                    spacing_wait = (
                        max(0.0, (60.0 / self.rpm) - (now - last_request))
                        if int(state['requests']) > 0
                        else 0.0
                    )
                    within_quota = (
                        int(state['requests']) < self.rpm
                        and int(state['tokens']) + need <= self.tpm
                    )
                    if within_quota and spacing_wait <= 0:
                        state['requests'] = int(state['requests']) + 1
                        state['tokens'] = int(state['tokens']) + need
                        state['last_request'] = now
                        self._write(state)
                        return waited
                    quota_wait = 0.0 if within_quota else self.window_seconds - (now - start)
                    wait_for = max(0.001, spacing_wait, quota_wait)
            self.sleep(wait_for)
            waited += wait_for


def _image_data_url(image: Path | str | bytes, max_side: int = 768) -> str:
    suffix = '.jpg'
    if isinstance(image, bytes):
        raw = image
    else:
        path = Path(image)
        raw = path.read_bytes()
        suffix = path.suffix.lower()
    mime = {
        '.png': 'image/png',
        '.webp': 'image/webp',
        '.gif': 'image/gif',
        '.jpeg': 'image/jpeg',
        '.jpg': 'image/jpeg',
    }.get(suffix, 'image/jpeg')
    try:
        from PIL import Image

        opened = Image.open(io.BytesIO(raw)).convert('RGB')
        opened.thumbnail((max_side, max_side))
        buffer = io.BytesIO()
        opened.save(buffer, format='JPEG', quality=80)
        raw = buffer.getvalue()
        mime = 'image/jpeg'
    except (ImportError, OSError):
        pass
    encoded = base64.b64encode(raw).decode('ascii')
    return f'data:{mime};base64,{encoded}'


def parse_vlm_json(content: str) -> dict[str, Any]:
    text = (content or '').strip()
    fenced = re.match(r'^```(?:json)?\s*(.*?)\s*```$', text, flags=re.IGNORECASE | re.DOTALL)
    if fenced:
        text = fenced.group(1)
    try:
        payload = json.loads(text)
    except json.JSONDecodeError:
        start, end = text.find('{'), text.rfind('}')
        if start < 0 or end <= start:
            raise ValueError('VLM response did not contain a JSON object')
        payload = json.loads(text[start:end + 1])
    if not isinstance(payload, dict):
        raise ValueError('VLM response JSON must be an object')
    return payload


class VLMClient:
    """Minimal SiliconFlow/OpenAI-compatible vision client with key rotation."""

    def __init__(
        self,
        *,
        api_keys: list[str] | None = None,
        base_url: str | None = None,
        model: str | None = None,
        limiter: SharedFileRateLimiter | None = None,
        timeout_seconds: float = 120.0,
        http_post: Callable[..., Any] | None = None,
        sleep: Callable[[float], None] = time.sleep,
        skip_throttle: bool = False,
    ) -> None:
        env = load_qc_environment()
        self.api_keys = list(api_keys) if api_keys is not None else effective_api_keys(env)
        raw_base = (base_url or env.get('QC_VLM_BASE_URL') or env.get('MODELHUB_BASE_URL') or DEFAULT_BASE_URL).rstrip('/')
        if not raw_base or 'siliconflow.cn' in raw_base.lower():
            raw_base = DEFAULT_BASE_URL
        self.base_url = raw_base
        raw_model = (model or env.get('QC_VLM_MODEL') or DEFAULT_MODEL).strip() or DEFAULT_MODEL
        if 'modelhub' in self.base_url.lower() and not (raw_model.startswith('auto/') or raw_model.startswith('siliconflow/')):
            raw_model = DEFAULT_MODEL
        self.model = raw_model
        self.timeout_seconds = float(timeout_seconds)
        self.http_post = http_post
        self.sleep = sleep
        self.skip_throttle = bool(skip_throttle)
        rpm = int(env.get('QC_VLM_RPM') or DEFAULT_RPM)
        tpm = int(env.get('QC_VLM_TPM') or DEFAULT_TPM)
        state_dir = Path(env.get('QC_VLM_RATE_STATE_DIR') or ROOT / '.cache' / 'vision_qc')
        self.limiter = limiter or SharedFileRateLimiter(state_dir / 'rate_limit.json', rpm, tpm)
        self._next_key = 0

    def _response(self, url: str, headers: dict[str, str], body: dict[str, Any]) -> tuple[int, str]:
        if self.http_post is not None:
            response = self.http_post(url, headers=headers, json=body)
            if isinstance(response, tuple) and len(response) == 2:
                return int(response[0]), str(response[1])
            if isinstance(response, dict):
                return 200, json.dumps(response)
            status = int(getattr(response, 'status_code', getattr(response, 'status', 500)))
            text = getattr(response, 'text', None)
            if text is None and hasattr(response, 'read'):
                text = response.read().decode('utf-8', errors='replace')
            return status, str(text or '')
        request = urllib.request.Request(
            url,
            data=json.dumps(body).encode('utf-8'),
            headers=headers,
            method='POST',
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout_seconds) as response:
                return int(response.status), response.read().decode('utf-8', errors='replace')
        except urllib.error.HTTPError as exc:
            return int(exc.code), exc.read().decode('utf-8', errors='replace')

    def chat_vision(
        self,
        *,
        system: str,
        user: str,
        images: Iterable[Path | str | bytes],
        temperature: float = 0.2,
        max_tokens: int = 900,
        json_mode: bool = True,
    ) -> str:
        if not self.api_keys:
            raise VLMUnavailable('no MODELHUB_API_KEY configured')
        image_list = list(images)
        parts: list[dict[str, Any]] = [{'type': 'text', 'text': user}]
        parts.extend({
            'type': 'image_url',
            'image_url': {'url': _image_data_url(image)},
        } for image in image_list)
        body: dict[str, Any] = {
            'model': self.model,
            'messages': [
                {'role': 'system', 'content': system},
                {'role': 'user', 'content': parts},
            ],
            'temperature': float(temperature),
            'max_tokens': int(max_tokens),
        }
        if json_mode:
            body['response_format'] = {'type': 'json_object'}
        if not self.skip_throttle and 'siliconflow' in self.base_url.lower():
            self.limiter.acquire(estimate_vision_tokens(f'{system}\n{user}', len(image_list), max_tokens))

        key_count = len(self.api_keys)
        order = [(self._next_key + offset) % key_count for offset in range(key_count)]
        errors: list[str] = []
        url = f'{self.base_url}/chat/completions'
        for round_index in range(3):
            for key_index in order:
                key = self.api_keys[key_index]
                headers = {
                    'Content-Type': 'application/json',
                    'Authorization': f'Bearer {key}',
                }
                try:
                    status, text = self._response(url, headers, body)
                except Exception as exc:
                    errors.append(f'network error: {type(exc).__name__}')
                    continue
                if status == 400 and 'response_format' in body:
                    body.pop('response_format', None)
                    errors.append('HTTP 400 with JSON mode')
                    continue
                if status in (401, 403, 429):
                    errors.append(f'HTTP {status}')
                    if status == 429:
                        self.sleep(min(2.0 * (round_index + 1), 6.0))
                    continue
                if status >= 400:
                    errors.append(f'HTTP {status}: {text[:160]}')
                    continue
                try:
                    payload = json.loads(text)
                    content = (((payload.get('choices') or [{}])[0].get('message') or {}).get('content') or '')
                except (ValueError, TypeError, AttributeError, IndexError) as exc:
                    errors.append(f'invalid API response: {type(exc).__name__}')
                    continue
                if not content:
                    errors.append('empty VLM response')
                    continue
                self._next_key = (key_index + 1) % key_count
                return str(content)
        raise VLMRequestError('VLM request failed: ' + '; '.join(errors[-6:]))

    def chat_vision_json(self, **kwargs: Any) -> dict[str, Any]:
        return parse_vlm_json(self.chat_vision(json_mode=True, **kwargs))


def _error_art_result(status: str, message: str) -> dict[str, Any]:
    return {
        'status': status,
        'scores': {},
        'total_score': 0.0,
        'passed': False,
        'failed_dimensions': list(ARTISTIC_RUBRIC),
        'defect_tags': [],
        'critique': message,
        'raw_response': '',
    }


def score_artistic_review(
    scores: dict[str, Any],
    *,
    critique: Any = '',
    raw_response: str = '',
) -> dict[str, Any]:
    """Apply the M7.12.2 gate to already-structured dimension scores."""
    clean: dict[str, float] = {}
    errors: list[str] = []
    for dimension, maximum in ARTISTIC_RUBRIC.items():
        value = scores.get(dimension) if isinstance(scores, dict) else None
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(float(value)):
            errors.append(f'{dimension} must be a finite number')
            continue
        number = float(value)
        if not 0.0 <= number <= maximum:
            errors.append(f'{dimension} must be between 0 and {maximum}')
            continue
        clean[dimension] = number
    if errors:
        result = _error_art_result('ERROR', '; '.join(errors))
        result['scores'] = clean
        result['raw_response'] = raw_response
        return result

    total = round(sum(clean.values()), 3)
    failed = [
        dimension
        for dimension, maximum in ARTISTIC_RUBRIC.items()
        if clean[dimension] < maximum * 0.60
    ]
    passed = total >= 85.0 and not failed
    tags: list[str] = []
    for dimension in failed:
        for tag in DIMENSION_DEFECT_TAGS[dimension]:
            if tag not in tags:
                tags.append(tag)
    if total < 85.0 and not tags:
        tags.append('narrative_fail')
    if not isinstance(critique, str):
        critique = json.dumps(critique, ensure_ascii=False, sort_keys=True)
    return {
        'status': 'PASS' if passed else 'FAIL',
        'scores': clean,
        'total_score': total,
        'passed': passed,
        'failed_dimensions': failed,
        'defect_tags': tags,
        'critique': critique,
        'raw_response': raw_response,
    }


def _validate_frames(frames: Iterable[Path | str]) -> tuple[list[Path], list[str]]:
    paths = [Path(frame).expanduser().resolve() for frame in frames]
    errors: list[str] = []
    if not paths:
        errors.append('at least one sampled frame is required')
    for path in paths:
        if not path.is_file():
            errors.append(f'frame not found: {path}')
        elif path.stat().st_size <= 0:
            errors.append(f'frame is empty: {path}')
    return paths, errors


def validate_offline_structure(
    mode: str,
    frames: Iterable[Path | str],
    story_beat: dict[str, Any] | None = None,
) -> dict[str, Any]:
    paths, errors = _validate_frames(frames)
    if mode == 'narrative' and (not isinstance(story_beat, dict) or not story_beat):
        errors.append('narrative mode requires a non-empty StoryBeat JSON object')
    return {
        'status': 'ERROR' if errors else 'VALID',
        'mode': mode,
        'frame_count': len(paths),
        'frames': [str(path) for path in paths],
        'story_beat_valid': isinstance(story_beat, dict) if mode == 'narrative' else None,
        'passed': False,
        'errors': errors,
    }


def artistic_frame_review(
    frames: Iterable[Path | str],
    *,
    client: VLMClient | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    paths, errors = _validate_frames(frames)
    if dry_run:
        return validate_offline_structure('artistic', paths)
    if errors:
        return _error_art_result('ERROR', '; '.join(errors))

    rubric = ', '.join(f'{name}=0..{maximum}' for name, maximum in ARTISTIC_RUBRIC.items())
    system = (
        'You are a strict senior animation art director. Judge only visible evidence in the '
        'ordered frames. Return one JSON object, no markdown.'
    )
    user = (
        'Review these sampled production frames as one coherent sequence. Score the following '
        f'dimensions using the exact point maxima: {rubric}. Return '
        '{"scores": {all eight keys}, "critique": "specific visible defects and strengths"}. '
        'Do not award points for elements that are not visible.'
    )
    vlm = client or VLMClient()
    try:
        raw = vlm.chat_vision(system=system, user=user, images=paths, max_tokens=1000, json_mode=True)
        payload = parse_vlm_json(raw)
        return score_artistic_review(
            payload.get('scores') if isinstance(payload.get('scores'), dict) else {},
            critique=payload.get('critique', ''),
            raw_response=raw,
        )
    except VLMUnavailable as exc:
        return _error_art_result('UNAVAILABLE', str(exc))
    except Exception as exc:
        return _error_art_result('ERROR', f'{type(exc).__name__}: {exc}')


def _flatten_text(value: Any) -> str:
    if value is None:
        return ''
    if isinstance(value, str):
        return value
    if isinstance(value, (int, float, bool)):
        return str(value)
    if isinstance(value, dict):
        return ' '.join(f'{key} {_flatten_text(item)}' for key, item in value.items())
    if isinstance(value, (list, tuple, set)):
        return ' '.join(_flatten_text(item) for item in value)
    return str(value)


def _pick_text(data: dict[str, Any], keys: Iterable[str]) -> str:
    return ' '.join(_flatten_text(data.get(key)) for key in keys if data.get(key) not in (None, '', [], {}))


def _narrative_fields(data: dict[str, Any]) -> dict[str, str]:
    return {
        'action': _pick_text(data, (
            'what_happened', 'summary', 'who_did_what', 'actions', 'action',
            'actor', 'speaker', 'target', 'description', 'outcome',
        )),
        'relationships': _pick_text(data, (
            'relationships', 'character_relationships', 'relationship',
            'actor', 'speaker', 'listener', 'characters',
        )),
        'key_prop_transfer': _pick_text(data, (
            'key_prop', 'prop', 'props', 'prop_transfer', 'transfer',
            'key_prop_transfer', 'prop_event', 'from_owner', 'to_owner',
        )),
        'causality': _pick_text(data, (
            'cause_of_change', 'cause', 'change_cause', 'trigger',
            'before', 'after', 'outcome', 'environment_event',
        )),
        'emotions': _pick_text(data, (
            'emotions', 'character_emotions', 'emotion', 'listener_emotion',
            'emotional_change',
        )),
    }


def _semantic_units(text: str) -> set[str]:
    normalized = re.sub(r'[^\w\u3400-\u9fff]+', ' ', (text or '').casefold()).strip()
    words = {word for word in normalized.split() if word}
    cjk = {char for char in normalized if '\u3400' <= char <= '\u9fff'}
    return words | cjk


def _coverage(expected: str, observed: str) -> float:
    expected_units = _semantic_units(expected)
    if not expected_units:
        return 1.0
    observed_units = _semantic_units(observed)
    return min(1.0, len(expected_units & observed_units) / len(expected_units))


def compare_silent_narrative(
    observations: dict[str, Any],
    story_beat: dict[str, Any],
    *,
    raw_response: str = '',
) -> dict[str, Any]:
    expected_fields = _narrative_fields(story_beat)
    observed_fields = _narrative_fields(observations)
    comparison: dict[str, dict[str, Any]] = {}
    earned = 0.0
    available = 0
    critical_failure = False
    for criterion, weight in NARRATIVE_WEIGHTS.items():
        expected = expected_fields[criterion]
        observed = observed_fields[criterion]
        applicable = bool(expected.strip())
        coverage = _coverage(expected, observed) if applicable else 1.0
        score = round(weight * coverage, 3) if applicable else float(weight)
        earned += score
        if applicable:
            available += 1
            if coverage < 0.40:
                critical_failure = True
        comparison[criterion] = {
            'max_score': weight,
            'score': score,
            'coverage': round(coverage, 3),
            'applicable': applicable,
        }
    clarity = round(earned, 3)
    passed = available > 0 and clarity >= 70.0 and not critical_failure
    tags: list[str] = []
    if comparison['key_prop_transfer']['applicable'] and comparison['key_prop_transfer']['coverage'] < 0.60:
        tags.append('interaction_fail')
    if not passed:
        tags.append('narrative_fail')
    return {
        'status': 'PASS' if passed else 'FAIL',
        'passed': passed,
        'narrative_clarity_score': clarity,
        'comparison': comparison,
        'defect_tags': tags,
        'observations': observations,
        'raw_response': raw_response,
    }


def silent_narrative_review(
    frames: Iterable[Path | str],
    story_beat: dict[str, Any],
    *,
    client: VLMClient | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    paths, errors = _validate_frames(frames)
    if not isinstance(story_beat, dict) or not story_beat:
        errors.append('story_beat must be a non-empty JSON object')
    if dry_run:
        return validate_offline_structure('narrative', paths, story_beat)
    if errors:
        return {
            'status': 'ERROR',
            'passed': False,
            'narrative_clarity_score': 0.0,
            'comparison': {},
            'defect_tags': [],
            'observations': {},
            'raw_response': '',
            'error': '; '.join(errors),
        }

    # Ground truth is intentionally not interpolated into either prompt.
    system = (
        'You are reviewing an ordered set of frames from a muted clip. There are no subtitles '
        'and no audio. Report only what a viewer can understand visually. Return JSON only.'
    )
    user = (
        'From these ordered frames, describe: what happened; who did what; the relationships '
        'between characters; the key prop and any transfer; what caused the visible change; '
        'and each character emotion. Return keys what_happened, who_did_what, relationships, '
        'key_prop, prop_transfer, cause_of_change, emotions. Do not assume dialogue or sound.'
    )
    vlm = client or VLMClient()
    try:
        raw = vlm.chat_vision(system=system, user=user, images=paths, max_tokens=1000, json_mode=True)
        observations = parse_vlm_json(raw)
        return compare_silent_narrative(observations, story_beat, raw_response=raw)
    except VLMUnavailable as exc:
        return {
            'status': 'UNAVAILABLE',
            'passed': False,
            'narrative_clarity_score': 0.0,
            'comparison': {},
            'defect_tags': [],
            'observations': {},
            'raw_response': '',
            'error': str(exc),
        }
    except Exception as exc:
        return {
            'status': 'ERROR',
            'passed': False,
            'narrative_clarity_score': 0.0,
            'comparison': {},
            'defect_tags': [],
            'observations': {},
            'raw_response': '',
            'error': f'{type(exc).__name__}: {exc}',
        }


evaluate_artistic_scores = score_artistic_review
review_artistic_frames = artistic_frame_review
review_silent_narrative = silent_narrative_review


def _read_story_beat(value: str | None) -> dict[str, Any] | None:
    if not value:
        return None
    path = Path(value)
    text = path.read_text(encoding='utf-8') if path.is_file() else value
    payload = json.loads(text)
    if not isinstance(payload, dict):
        raise ValueError('StoryBeat JSON must be an object')
    return payload


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--mode', choices=('artistic', 'narrative'), default='artistic')
    parser.add_argument('--frames', nargs='+', type=Path, required=True)
    parser.add_argument('--story-beat', help='StoryBeat JSON file or inline JSON (narrative mode)')
    parser.add_argument('--dry-run', action='store_true', help='validate inputs without calling a VLM')
    parser.add_argument('--out', type=Path, default=None)
    args = parser.parse_args(argv)
    try:
        story_beat = _read_story_beat(args.story_beat)
        if args.mode == 'narrative':
            result = silent_narrative_review(
                args.frames,
                story_beat if isinstance(story_beat, dict) else {},
                dry_run=args.dry_run,
            )
        else:
            result = artistic_frame_review(args.frames, dry_run=args.dry_run)
    except Exception as exc:
        result = {'status': 'ERROR', 'passed': False, 'error': f'{type(exc).__name__}: {exc}'}
    text = json.dumps(result, ensure_ascii=False, indent=2) + '\n'
    if args.out is not None:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(text, encoding='utf-8')
    sys.stdout.write(text)
    return 0 if result.get('status') in ('PASS', 'VALID') else (1 if result.get('status') == 'FAIL' else 2)


if __name__ == '__main__':
    raise SystemExit(main())
