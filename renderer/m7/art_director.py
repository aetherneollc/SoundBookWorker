#!/usr/bin/env python3
"""Schema-guarded M7 Style Bible loader and story-specific art director."""
from __future__ import annotations

import argparse
import copy
import json
import os
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
STYLES_DIR = ROOT / 'configs' / 'styles'
SCHEMA_PATH = ROOT / 'configs' / 'schemas' / 'style_bible.schema.json'
BUDGET_PATH = ROOT / 'configs' / 'budget.json'
WORKER_ENV = ROOT / '.env'
STUDIO_ENV = Path(r'D:\wordk\动态漫\SoundBookCF\studio_app\.env')
DEFAULT_DEEPSEEK_BASE_URL = 'https://api.deepseek.com/v1'
DEFAULT_DEEPSEEK_MODEL = 'deepseek-chat'

MATERIAL_CATEGORIES = (
    'matte_plastic',
    'painted_metal',
    'bare_metal',
    'fabric',
    'rubber',
    'skin',
    'glass',
    'stone',
    'wood',
    'emissive',
)
PALETTE_COLOR_KEYS = (
    'primary',
    'secondary',
    'neutral_mid',
    'neutral_light',
    'accent_normal',
    'accent_alert',
)
REQUIRED_STYLE_KEYS = (
    'version',
    'style_id',
    'template_id',
    'genre',
    'era',
    'summary',
    'shape_language',
    'character_proportions',
    'architecture_language',
    'palette',
    'material_rules',
    'shader_mode',
    'lighting_rules',
    'atmosphere',
    'camera_rules',
    'motion_exaggeration',
    'vfx_style',
    'forbidden_elements',
)
HEX_COLOR = re.compile(r'^#[0-9a-fA-F]{6}$')


class StyleBibleValidationError(ValueError):
    """A Style Bible failed either JSON Schema or built-in validation."""


class ArtDirectorUnavailable(RuntimeError):
    """Optional LLM tuning was requested but could not legally be performed."""


def _material(
    color: str,
    *,
    roughness: float,
    metallic: float = 0.0,
    normal_strength: float = 0.25,
    emissive_strength: float = 0.0,
    notes: str,
) -> dict[str, Any]:
    return {
        'color': color,
        'roughness': roughness,
        'metallic': metallic,
        'normal_strength': normal_strength,
        'emissive_strength': emissive_strength,
        'notes': notes,
    }


BUILTIN_CINEMATIC_SCIFI: dict[str, Any] = {
    'version': 1,
    'style_id': 'cinematic_scifi',
    'template_id': 'CINEMATIC_SCIFI',
    'genre': 'Science fiction, grounded industrial base',
    'era': 'Near-future enclosed station, no neon city',
    'summary': 'Clean industrial science fiction with blue-gray architecture, cyan practicals, and red restricted to alerts.',
    'shape_language': 'Large simple masses, thick frames, and beveled inset panels that catch rim light.',
    'character_proportions': {
        'heads': 7.4,
        'silhouette': 'Distinct adult silhouettes per lead character; never a shared default body.',
        'face': 'Planar cheeks and readable brow; no pore detail and no blown highlights.',
        'costume': 'Layered cloth and painted plates over body; no #000000 black.',
    },
    'architecture_language': 'Dominant axis per room with foreground, midground action plane, and far closure.',
    'palette': {
        'primary': '#141D29',
        'secondary': '#344554',
        'neutral_mid': '#79858F',
        'neutral_light': '#C6D6DC',
        'accent_normal': '#44C8E2',
        'accent_alert': '#EF4237',
        'usage': 'Blue-gray architecture, metallic mid/light surfaces, cyan normal emissive, red alert only.',
        'forbidden_colors': [
            {'hex': '#000000', 'name': 'pure black', 'reason': 'Crushes clothing silhouette.'},
            {'hex': '#2F6A3A', 'name': 'green wall', 'reason': 'Clashes with blue-gray sci-fi palette.'},
            {'hex': '#E2B100', 'name': 'yellow hazard', 'reason': 'Cheap game-asset hazard stripe look.'},
        ],
    },
    'material_rules': {
        'matte_plastic': _material('#344554', roughness=0.72, notes='Panels and housings.'),
        'painted_metal': _material('#3E5160', roughness=0.45, metallic=0.62, notes='Structural frames and doors.'),
        'bare_metal': _material('#79858F', roughness=0.32, metallic=1.0, notes='Brushed trim and instruments.'),
        'fabric': _material('#243240', roughness=0.88, notes='Uniforms lifted above #000000.'),
        'rubber': _material('#1E2A34', roughness=0.92, notes='Seals, boots, grips.'),
        'skin': _material('#C4A394', roughness=0.58, notes='Muted skin without blown highlights.'),
        'glass': _material('#C6D6DC', roughness=0.08, notes='Visors and clean glass.'),
        'stone': _material('#5C6B76', roughness=0.90, notes='Cool matte structural stone.'),
        'wood': _material('#6A5E54', roughness=0.80, notes='Desaturated rare trim.'),
        'emissive': _material('#44C8E2', roughness=0.42, normal_strength=0.0, emissive_strength=1.2, notes='Cyan normal, red alert only.'),
    },
    'shader_mode': 'stylized_pbr',
    'lighting_rules': {
        'intent': 'Separate actor from dim blue-gray set with motivated key, soft fill, and cool rim.',
        'key': 'Cool white high three-quarter angle locked per scene.',
        'fill': 'Dim blue-gray preserving dark fabric readability.',
        'rim': 'Cool #C6D6DC or subtle #44C8E2 separation edge.',
        'contrast': 'Modeled faces with natural room falloff.',
        'practicals': 'Architectural cyan fixtures; red only in alert states.',
        'shadow': 'Soft shadows plus baked static AO.',
        'preferred_presets': ['cold_industrial', 'low_key_suspense', 'soft_dialogue', 'red_alert'],
    },
    'atmosphere': {
        'fog': 'Thin cool haze in wide rooms; off for close-ups.',
        'particles': 'Sparse dust in key beams only.',
        'air': 'Enclosed industrial atmosphere.',
    },
    'camera_rules': {
        'sensor_width_mm': 36.0,
        'sensor_height_mm': 24.0,
        'focal_ranges_mm': {
            'establishing': [18, 28],
            'wide': [24, 35],
            'full': [28, 40],
            'medium': [35, 55],
            'over_the_shoulder': [40, 65],
            'close_up': [70, 105],
            'insert': [85, 135],
        },
        'movement': 'Slow motivated moves; no arbitrary orbiting.',
    },
    'motion_exaggeration': {
        'scale': 0.15,
        'description': 'Grounded timing and weight.',
    },
    'vfx_style': {
        'approach': 'Motivated practical device effects.',
        'emissive': 'Cyan normal, red alert only.',
        'particles': 'Sparse dust and contact sparks.',
        'outline': {'enabled': False, 'color': '#141D29', 'width_px': 0},
    },
    'forbidden_elements': [
        'Green walls and yellow hazard stripes.',
        'Pure black #000000 clothing.',
        'Pixelation, CRT scanlines, and M6 PS2 grade.',
    ],
}


def _read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding='utf-8'))


def _dotenv_values(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    try:
        lines = path.read_text(encoding='utf-8-sig').splitlines()
    except OSError:
        return values
    for raw in lines:
        line = raw.strip()
        if not line or line.startswith('#') or '=' not in line:
            continue
        if line.startswith('export '):
            line = line[7:].lstrip()
        key, value = line.split('=', 1)
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ('"', "'"):
            value = value[1:-1]
        if key.strip():
            values[key.strip()] = value
    return values


def _environment() -> dict[str, str]:
    values = _dotenv_values(STUDIO_ENV)
    values.update(_dotenv_values(WORKER_ENV))
    values.update(os.environ)
    return values


def style_bible_errors(style_bible: Any, *, use_jsonschema: bool = True) -> list[str]:
    """Return all schema-independent errors plus JSON Schema errors when available."""
    errors: list[str] = []
    if not isinstance(style_bible, dict):
        return ['style_bible must be a JSON object']

    for key in REQUIRED_STYLE_KEYS:
        if key not in style_bible:
            errors.append(f'missing required key: {key}')
    if style_bible.get('version') != 1:
        errors.append('version must equal 1')
    for key in ('style_id', 'template_id', 'genre', 'era', 'summary', 'shape_language', 'architecture_language'):
        if key in style_bible and not str(style_bible.get(key) or '').strip():
            errors.append(f'{key} must be a non-empty string')

    palette = style_bible.get('palette')
    if not isinstance(palette, dict) or not palette:
        errors.append('palette must be a non-empty object')
    else:
        for name in PALETTE_COLOR_KEYS:
            color = palette.get(name)
            if not isinstance(color, str) or not HEX_COLOR.fullmatch(color):
                errors.append(f'palette.{name} must be #RRGGBB')
        if not str(palette.get('usage') or '').strip():
            errors.append('palette.usage must be a non-empty string')
        forbidden_colors = palette.get('forbidden_colors')
        if not isinstance(forbidden_colors, list) or len(forbidden_colors) < 3:
            errors.append('palette.forbidden_colors must contain at least 3 entries')

    materials = style_bible.get('material_rules')
    if not isinstance(materials, dict):
        errors.append('material_rules must be an object')
    else:
        missing = [name for name in MATERIAL_CATEGORIES if name not in materials]
        extra = [name for name in materials if name not in MATERIAL_CATEGORIES]
        if missing:
            errors.append('missing material categories: ' + ', '.join(missing))
        if extra:
            errors.append('unknown material categories: ' + ', '.join(extra))
        if len(materials) != 10:
            errors.append(f'material_rules must contain exactly 10 categories, got {len(materials)}')
        for category, spec in materials.items():
            if not isinstance(spec, dict):
                errors.append(f'material_rules.{category} must be an object')
                continue
            color = spec.get('color')
            if not isinstance(color, str) or not HEX_COLOR.fullmatch(color):
                errors.append(f'material_rules.{category}.color must be a hex color')
            for field in ('roughness', 'metallic'):
                value = spec.get(field)
                if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 <= float(value) <= 1:
                    errors.append(f'material_rules.{category}.{field} must be between 0 and 1')
            if not str(spec.get('notes') or '').strip():
                errors.append(f'material_rules.{category}.notes must be non-empty')

    camera_rules = style_bible.get('camera_rules')
    if not isinstance(camera_rules, dict):
        errors.append('camera_rules must be an object')
    else:
        sensor = camera_rules.get('sensor_width_mm')
        if isinstance(sensor, bool) or not isinstance(sensor, (int, float)) or sensor <= 0:
            errors.append('camera_rules.sensor_width_mm must be positive')
        focals = camera_rules.get('focal_ranges_mm')
        if not isinstance(focals, dict) or not focals:
            errors.append('camera_rules.focal_ranges_mm must be a non-empty object')

    forbidden = style_bible.get('forbidden_elements')
    if (
        not isinstance(forbidden, list)
        or len(forbidden) < 3
        or not all(isinstance(rule, str) and rule.strip() for rule in forbidden)
    ):
        errors.append('forbidden_elements must contain at least three non-empty rules')

    if use_jsonschema and SCHEMA_PATH.is_file():
        try:
            import jsonschema

            schema = _read_json(SCHEMA_PATH)
            validator = jsonschema.Draft202012Validator(schema)
            for error in sorted(validator.iter_errors(style_bible), key=lambda item: list(item.path)):
                location = '.'.join(str(part) for part in error.path) or '<root>'
                errors.append(f'jsonschema {location}: {error.message}')
        except ImportError:
            pass
        except (OSError, ValueError, TypeError) as exc:
            errors.append(f'could not validate style schema: {exc}')
    return errors


def validate_style_bible(
    style_bible: Any,
    *,
    raise_on_error: bool = True,
    use_jsonschema: bool = True,
) -> bool:
    errors = style_bible_errors(style_bible, use_jsonschema=use_jsonschema)
    if errors and raise_on_error:
        raise StyleBibleValidationError('Invalid style_bible:\n- ' + '\n- '.join(errors))
    return not errors


def load_style_template(template_id: str = 'cinematic_scifi') -> dict[str, Any]:
    safe_id = str(template_id or '').strip()
    if not safe_id or not re.fullmatch(r'[A-Za-z0-9_-]+', safe_id):
        raise ValueError(f'invalid template_id: {template_id!r}')
    path = STYLES_DIR / f'{safe_id}.json'
    if path.is_file():
        template = _read_json(path)
    elif safe_id == 'cinematic_scifi':
        template = copy.deepcopy(BUILTIN_CINEMATIC_SCIFI)
    else:
        raise FileNotFoundError(f'Style Bible template not found: {path}')
    validate_style_bible(template)
    return copy.deepcopy(template)


load_style_bible = load_style_template


def _budget_allows_deepseek(path: Path = BUDGET_PATH) -> tuple[bool, str]:
    if not path.is_file():
        return True, ''
    try:
        payload = _read_json(path)
    except (OSError, ValueError, TypeError) as exc:
        return False, f'invalid budget config: {exc}'
    if not isinstance(payload, dict):
        return False, 'budget config must be an object'
    section = payload.get('deepseek')
    if not isinstance(section, dict):
        section = payload.get('llm') if isinstance(payload.get('llm'), dict) else payload
    for key in ('enabled', 'allow_llm', 'allow_deepseek'):
        if key in section and not bool(section[key]):
            return False, f'budget config sets {key}=false'
    for key in ('max_calls', 'request_budget', 'daily_budget_usd', 'max_usd', 'budget_usd'):
        if key in section:
            try:
                if float(section[key]) <= 0:
                    return False, f'budget config sets {key}={section[key]}'
            except (TypeError, ValueError):
                return False, f'budget config has invalid {key}'
    return True, ''


def _parse_json_object(text: str) -> dict[str, Any]:
    raw = (text or '').strip()
    fenced = re.match(r'^```(?:json)?\s*(.*?)\s*```$', raw, re.IGNORECASE | re.DOTALL)
    if fenced:
        raw = fenced.group(1)
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError:
        start, end = raw.find('{'), raw.rfind('}')
        if start < 0 or end <= start:
            raise ValueError('DeepSeek response did not contain JSON')
        payload = json.loads(raw[start:end + 1])
    if not isinstance(payload, dict):
        raise ValueError('DeepSeek response must be an object')
    return payload


def _call_deepseek(story_brief: str, genre: str, template: dict[str, Any]) -> dict[str, Any]:
    allowed, reason = _budget_allows_deepseek()
    if not allowed:
        raise ArtDirectorUnavailable(f'DeepSeek tuning blocked by configs/budget.json: {reason}')
    env = _environment()
    api_key = str(env.get('DEEPSEEK_API_KEY') or '').strip()
    if not api_key:
        raise ArtDirectorUnavailable('DEEPSEEK_API_KEY is not configured')
    base_url = str(env.get('DEEPSEEK_BASE_URL') or DEFAULT_DEEPSEEK_BASE_URL).rstrip('/')
    model = str(env.get('DEEPSEEK_MODEL') or DEFAULT_DEEPSEEK_MODEL).strip()
    prompt = {
        'story_brief': story_brief,
        'genre': genre,
        'template_palette': {k: template['palette'][k] for k in PALETTE_COLOR_KEYS if k in template['palette']},
        'template_architecture_language': template['architecture_language'],
        'template_forbidden_elements': template['forbidden_elements'],
        'instruction': (
            'Return only a conservative tuning patch with keys palette_accents '
            '(accent_normal or neutral_light hex only), architecture_note '
            '(short sentence appended to architecture_language), and forbidden_elements '
            '(short strings). Do not return a replacement Style Bible or material schema.'
        ),
    }
    body = {
        'model': model,
        'messages': [
            {
                'role': 'system',
                'content': 'You tune an existing production Style Bible without changing its structure.',
            },
            {'role': 'user', 'content': json.dumps(prompt, ensure_ascii=False)},
        ],
        'temperature': 0.2,
        'max_tokens': 600,
        'response_format': {'type': 'json_object'},
    }
    request = urllib.request.Request(
        f'{base_url}/chat/completions',
        data=json.dumps(body).encode('utf-8'),
        headers={
            'Content-Type': 'application/json',
            'Authorization': f'Bearer {api_key}',
        },
        method='POST',
    )
    try:
        with urllib.request.urlopen(request, timeout=90) as response:
            payload = json.loads(response.read().decode('utf-8'))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode('utf-8', errors='replace')[:240]
        raise ArtDirectorUnavailable(f'DeepSeek HTTP {exc.code}: {detail}') from exc
    except (OSError, ValueError) as exc:
        raise ArtDirectorUnavailable(f'DeepSeek request failed: {exc}') from exc
    content = (((payload.get('choices') or [{}])[0].get('message') or {}).get('content') or '')
    return _parse_json_object(str(content))


def _apply_tuning(template: dict[str, Any], tuning: dict[str, Any]) -> dict[str, Any]:
    tuned = copy.deepcopy(template)
    palette_patch = tuning.get('palette_accents')
    allowed_palette = {'accent_normal', 'neutral_light'}
    if isinstance(palette_patch, dict):
        for key, value in palette_patch.items():
            if key in allowed_palette and key in tuned['palette'] and isinstance(value, str) and HEX_COLOR.fullmatch(value):
                tuned['palette'][key] = value.upper()

    arch_note = tuning.get('architecture_note')
    if isinstance(arch_note, str) and arch_note.strip():
        note = arch_note.strip()[:200]
        if note not in tuned['architecture_language']:
            tuned['architecture_language'] = tuned['architecture_language'].rstrip() + ' ' + note

    forbidden = tuning.get('forbidden_elements', tuning.get('forbidden_rules'))
    if isinstance(forbidden, list):
        combined_rules = list(tuned['forbidden_elements'])
        for rule in forbidden:
            text = str(rule).strip() if isinstance(rule, str) else ''
            if text and len(text) <= 180 and text not in combined_rules:
                combined_rules.append(text)
        tuned['forbidden_elements'] = combined_rules[:16]
    return tuned


def generate_style_bible(
    story_brief: str,
    genre: str,
    template_id: str = 'cinematic_scifi',
    use_llm: bool = False,
) -> dict[str, Any]:
    """Generate from a validated template; LLM use can only apply a clamped patch."""
    template = load_style_template(template_id)
    result = copy.deepcopy(template)
    if use_llm:
        tuning = _call_deepseek(str(story_brief or ''), str(genre or ''), template)
        result = _apply_tuning(template, tuning)
    validate_style_bible(result)
    return result


def _hex_to_godot(color: str) -> list[float]:
    value = color.lstrip('#')
    if len(value) == 6:
        value += 'FF'
    return [round(int(value[index:index + 2], 16) / 255.0, 6) for index in (0, 2, 4, 6)]


def resolve_palette_for_godot(style_bible: dict[str, Any]) -> dict[str, list[float]]:
    """Resolve the validated 6-color palette to Godot-ready RGBA values."""
    validate_style_bible(style_bible)
    return {
        name: _hex_to_godot(style_bible['palette'][name])
        for name in PALETTE_COLOR_KEYS
        if name in style_bible['palette']
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--template', default='cinematic_scifi')
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--story-brief', default='')
    parser.add_argument('--genre', default='science_fiction')
    parser.add_argument('--use-llm', action='store_true')
    args = parser.parse_args(argv)
    try:
        bible = generate_style_bible(
            args.story_brief,
            args.genre,
            template_id=args.template,
            use_llm=args.use_llm,
        )
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(bible, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    except Exception as exc:
        print(f'art_director failed: {exc}', file=sys.stderr)
        return 1
    print(f'Wrote validated Style Bible: {args.out}', flush=True)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
