#!/usr/bin/env python3
"""M7.1 Open Asset & License Compliance Audit System.

Classifies asset licenses, resolves metadata-vs-evidence conflicts conservatively,
archives raw license proof files with SHA256 hashes, quarantines unknown or
conflicting assets, evaluates compliance for ``publish_film`` and
``publish_asset_zip`` scenarios, exports clean redistributable asset bundles,
and generates ``ASSET_LICENSES.json`` and ``THIRD_PARTY_NOTICES.md``.

CLI::

    python tools/m7/license_audit.py audit
    python tools/m7/license_audit.py check --scenario publish_film
    python tools/m7/license_audit.py check --scenario publish_asset_zip
    python tools/m7/license_audit.py export-zip --out clean_assets.zip
    python tools/m7/license_audit.py audit-pack path/to/pack --pack-id my_pack --claimed-license CC0-1.0
"""
from __future__ import annotations

import argparse
import copy
import datetime as dt
import hashlib
import json
import re
import shutil
import sys
import zipfile
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_MEDIA_ASSETS_DIR = ROOT / 'media' / 'assets3d'
DEFAULT_ASSETS_DIR = ROOT / 'assets'
DEFAULT_EVIDENCE_DIR = ROOT / 'assets' / 'licenses' / 'evidence'
DEFAULT_QUARANTINE_DIR = ROOT / 'assets' / 'quarantine'
DEFAULT_ASSET_LICENSES_JSON = ROOT / 'ASSET_LICENSES.json'
DEFAULT_THIRD_PARTY_NOTICES_MD = ROOT / 'THIRD_PARTY_NOTICES.md'

BLOCKED_LICENSE_IDS = frozenset({'UNKNOWN', 'unspecified', 'CONFLICT', 'NON-COMMERCIAL', ''})

# Strictness ranking used when conservatively reconciling two commercial-OK licenses.
# Higher rank = stricter / more restrictive obligation or fewer redistribution rights.
_LICENSE_STRICTNESS: dict[str, int] = {
    'CC0-1.0': 10,
    'MIT': 20,
    'BSD-3-Clause': 25,
    'Apache-2.0': 30,
    'CC-BY-3.0': 35,
    'CC-BY-4.0': 40,
    'QAL-1.0': 70,
    'Mixamo-ToS': 75,
    'fal-ToS': 80,
    'CMU-Mocap': 85,
    'NON-COMMERCIAL': 95,
    'UNKNOWN': 100,
    'CONFLICT': 110,
}

LICENSE_POLICY: dict[str, dict[str, Any]] = {
    'CC0-1.0': {
        'license_id': 'CC0-1.0',
        'name': 'Creative Commons Zero v1.0 Universal',
        'spdx_url': 'https://creativecommons.org/publicdomain/zero/1.0/',
        'commercial_ok': True,
        'modify_ok': True,
        'redistribute_raw': True,
        'attribution_required': False,
        'production_allowed': True,
        'notes': 'Public domain dedication; commercial use, modification, and raw redistribution permitted without attribution.',
    },
    'CC-BY-4.0': {
        'license_id': 'CC-BY-4.0',
        'name': 'Creative Commons Attribution 4.0 International',
        'spdx_url': 'https://creativecommons.org/licenses/by/4.0/',
        'commercial_ok': True,
        'modify_ok': True,
        'redistribute_raw': True,
        'attribution_required': True,
        'production_allowed': True,
        'notes': 'Commercial use, modification, and raw redistribution permitted with attribution.',
    },
    'CC-BY-3.0': {
        'license_id': 'CC-BY-3.0',
        'name': 'Creative Commons Attribution 3.0 Unported',
        'spdx_url': 'https://creativecommons.org/licenses/by/3.0/',
        'commercial_ok': True,
        'modify_ok': True,
        'redistribute_raw': True,
        'attribution_required': True,
        'production_allowed': True,
        'notes': 'Commercial use, modification, and raw redistribution permitted with attribution.',
    },
    'MIT': {
        'license_id': 'MIT',
        'name': 'MIT License',
        'spdx_url': 'https://opensource.org/licenses/MIT',
        'commercial_ok': True,
        'modify_ok': True,
        'redistribute_raw': True,
        'attribution_required': True,
        'production_allowed': True,
        'notes': 'Commercial use, modification, and raw redistribution permitted with copyright and permission notice.',
    },
    'BSD-3-Clause': {
        'license_id': 'BSD-3-Clause',
        'name': 'BSD 3-Clause "New" or "Revised" License',
        'spdx_url': 'https://opensource.org/licenses/BSD-3-Clause',
        'commercial_ok': True,
        'modify_ok': True,
        'redistribute_raw': True,
        'attribution_required': True,
        'production_allowed': True,
        'notes': 'Commercial use, modification, and raw redistribution permitted with copyright notice and disclaimer.',
    },
    'Apache-2.0': {
        'license_id': 'Apache-2.0',
        'name': 'Apache License 2.0',
        'spdx_url': 'https://www.apache.org/licenses/LICENSE-2.0',
        'commercial_ok': True,
        'modify_ok': True,
        'redistribute_raw': True,
        'attribution_required': True,
        'production_allowed': True,
        'notes': 'Commercial use, modification, and raw redistribution permitted with attribution and NOTICE preservation.',
    },
    'QAL-1.0': {
        'license_id': 'QAL-1.0',
        'name': 'Quaternius Asset License v1.0 (updated Aug 28, 2026)',
        'spdx_url': 'https://quaternius.com/license.html',
        'commercial_ok': True,
        'modify_ok': True,
        'redistribute_raw': False,
        'attribution_required': False,
        'production_allowed': True,
        'notes': 'Allows commercial rendered film/game output; prohibits raw asset redistribution',
    },
    'Mixamo-ToS': {
        'license_id': 'Mixamo-ToS',
        'name': 'Adobe Mixamo Terms of Service',
        'spdx_url': 'https://www.adobe.com/legal/terms.html',
        'commercial_ok': True,
        'modify_ok': True,
        'redistribute_raw': False,
        'attribution_required': False,
        'production_allowed': True,
        'notes': 'Allows commercial rendered output and modification; prohibits raw asset redistribution.',
    },
    'fal-ToS': {
        'license_id': 'fal-ToS',
        'name': 'fal.ai Terms of Service (Generated Output)',
        'spdx_url': 'https://fal.ai/terms',
        'commercial_ok': True,
        'modify_ok': True,
        'redistribute_raw': False,
        'attribution_required': False,
        'production_allowed': True,
        'notes': 'Commercial output per fal.ai ToS; raw asset redistribution disabled unless independently verified.',
    },
    'CMU-Mocap': {
        'license_id': 'CMU-Mocap',
        'name': 'CMU Graphics Lab Motion Capture Database License',
        'spdx_url': 'http://mocap.cs.cmu.edu/',
        'commercial_ok': True,
        'modify_ok': True,
        'redistribute_raw': False,
        'attribution_required': True,
        'production_allowed': True,
        'notes': 'Free for research and commercial products; prohibits direct resale/redistribution of raw motion data; requests acknowledgment.',
    },
    'NON-COMMERCIAL': {
        'license_id': 'NON-COMMERCIAL',
        'name': 'Non-Commercial / Restricted License',
        'spdx_url': '',
        'commercial_ok': False,
        'modify_ok': False,
        'redistribute_raw': False,
        'attribution_required': True,
        'production_allowed': False,
        'notes': 'Non-commercial license detected; quarantined and blocked from commercial production.',
    },
    'UNKNOWN': {
        'license_id': 'UNKNOWN',
        'name': 'Unknown / Unverified License',
        'spdx_url': '',
        'commercial_ok': False,
        'modify_ok': False,
        'redistribute_raw': False,
        'attribution_required': True,
        'production_allowed': False,
        'notes': 'Unknown or unverified license; quarantined and blocked from production.',
    },
    'CONFLICT': {
        'license_id': 'CONFLICT',
        'name': 'Conflicting License Metadata / Evidence',
        'spdx_url': '',
        'commercial_ok': False,
        'modify_ok': False,
        'redistribute_raw': False,
        'attribution_required': True,
        'production_allowed': False,
        'notes': 'Conflicting license evidence that cannot be safely reconciled; quarantined and blocked from production.',
    },
}

_NON_COMMERCIAL_RE = re.compile(
    r'(?i)(\bby-nc(?:-[a-z0-9.]+)?\b|\bcc[\s_-]*by[\s_-]*nc\b|\bnon[\s-]?commercial\b|'
    r'personal\s+use\s+only|not\s+for\s+commercial|no\s+commercial\s+use|academic\s+use\s+only)'
)
_QAL_RE = re.compile(
    r'(?i)(\bqal[\s_-]*1(?:\.0)?\b|quaternius\s+asset\s+licen[sc]e|'
    r'quaternius\.com/licen[sc]e|updated\s+aug(?:ust)?\s+28,?\s+2026)'
)
_REDIST_RESTRICT_RE = re.compile(
    r'(?i)(prohibits?\s+raw\s+(?:asset\s+)?redistribution|'
    r'(?:may|must|do)\s+not\s+(?:resell|redistribute|re-?distribute|share\s+raw)|'
    r'cannot\s+(?:resell|redistribute)|'
    r'redistribution\s+(?:of\s+(?:the\s+)?raw\s+assets?\s+)?is\s+(?:strictly\s+)?prohibited|'
    r'not\s+permitted\s+to\s+redistribute|'
    r'do\s+not\s+redistribute\s+or\s+resell)'
)
_MIXAMO_RE = re.compile(r'(?i)(\bmixamo[\s_-]*tos\b|\badobe\s+mixamo\b|\bmixamo\b)')
_FAL_RE = re.compile(r'(?i)(\bfal[\s_-]*tos\b|\bfal\.ai\b|fal-ai/|fal\.ai\s+terms\s+of\s+service)')
_CMU_RE = re.compile(r'(?i)(mocap\.cs\.cmu\.edu|cmu[\s_-]*mocap|carnegie\s+mellon\s+university\s+graphics\s+lab)')
_CC_BY_4_RE = re.compile(
    r'(?i)(\bcc[\s_-]*by[\s_-]*4\.0\b|creativecommons\.org/licenses/by/4\.0|'
    r'attribution\s+4\.0\s+international)'
)
_CC_BY_3_RE = re.compile(
    r'(?i)(\bcc[\s_-]*by[\s_-]*3\.0\b|creativecommons\.org/licenses/by/3\.0|'
    r'attribution\s+3\.0\s+unported)'
)
_APACHE_2_RE = re.compile(
    r'(?i)(\bapache[\s_-]*2(?:\.0)?\b|apache\s+license,?\s+version\s+2\.0|'
    r'apache\.org/licenses/license-2\.0)'
)
_BSD_3_RE = re.compile(
    r'(?i)(\bbsd[\s_-]*3[\s_-]*clause\b|redistribution\s+and\s+use\s+in\s+source\s+and\s+binary\s+forms)'
)
_MIT_RE = re.compile(
    r'(?i)(^\s*mit\s*$|\bmit\s+licen[sc]e\b|permission\s+is\s+hereby\s+granted,\s+free\s+of\s+charge)'
)
_CC0_RE = re.compile(
    r'(?i)(\bcc0(?:[\s_-]*1\.0)?\b|creative\s+commons\s+zero|'
    r'creativecommons\.org/publicdomain/zero/1\.0|public\s+domain\s+dedication)'
)

_LICENSE_FILE_RE = re.compile(
    r'(?i)^(licen[sc]e[^/]*|copying[^/]*|notice[^/]*|terms[^/]*|cmu_readmefirst)(\.txt|\.md)?$'
)
_README_FILE_RE = re.compile(r'(?i)^readme[^/]*(\.txt|\.md)?$')
_ASSET_EXTENSIONS = frozenset({
    '.glb', '.gltf', '.fbx', '.obj', '.blend', '.bvh',
    '.wav', '.ogg', '.mp3', '.flac', '.hdr', '.exr',
})


def utc_now() -> str:
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat().replace('+00:00', 'Z')


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open('rb') as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b''):
            digest.update(chunk)
    return digest.hexdigest()


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _rel_posix(path: Path, root: Path = ROOT) -> str:
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return path.as_posix()


def get_license_policy(license_id: str) -> dict[str, Any]:
    """Return a fresh copy of the policy dict for a canonical license ID."""
    key = license_id if license_id in LICENSE_POLICY else 'UNKNOWN'
    return copy.deepcopy(LICENSE_POLICY[key])


def classify_license_string(raw: str | dict | None) -> dict[str, Any]:
    """Classify a license string or metadata dict into a canonical M7.1 license policy dict."""
    if isinstance(raw, dict):
        # Check explicit non-commercial or CONFLICT across all metadata fields first.
        all_fields = [
            raw.get('license_id'),
            raw.get('spdx'),
            raw.get('license'),
            raw.get('name'),
            raw.get('id'),
            raw.get('notes'),
        ]
        combined = ' '.join(str(v) for v in all_fields if v)
        if _NON_COMMERCIAL_RE.search(combined):
            return get_license_policy('NON-COMMERCIAL')

        # If license_id or spdx explicitly declares UNKNOWN / unspecified / CONFLICT,
        # NEVER allow free-text notes to override it into a permissive license.
        for primary_key in ('license_id', 'spdx'):
            val = raw.get(primary_key)
            if val is None or str(val).strip() == '':
                continue
            low = str(val).strip().lower()
            if low == 'conflict':
                return get_license_policy('CONFLICT')
            if low in {'unknown', 'unspecified', 'none', 'n/a'}:
                return get_license_policy('UNKNOWN')
            classified = classify_license_string(str(val))
            if classified['license_id'] != 'UNKNOWN':
                return classified

        for fallback_key in ('license', 'name', 'id'):
            val = raw.get(fallback_key)
            if not val:
                continue
            classified = classify_license_string(str(val))
            if classified['license_id'] != 'UNKNOWN':
                return classified

        return get_license_policy('UNKNOWN')

    if raw is None:
        return get_license_policy('UNKNOWN')
    text = str(raw).strip()
    if not text or text.lower() in {'unspecified', 'unknown', 'none', 'n/a'}:
        return get_license_policy('UNKNOWN')
    if text.upper() == 'CONFLICT':
        return get_license_policy('CONFLICT')

    # 1. Explicit non-commercial MUST win before any permissive check.
    if _NON_COMMERCIAL_RE.search(text):
        return get_license_policy('NON-COMMERCIAL')

    # 2. Quaternius Asset License (QAL-1.0) MUST be checked before CC0.
    if _QAL_RE.search(text):
        return get_license_policy('QAL-1.0')

    # 3. Mixamo / fal.ai / CMU ToS.
    if _MIXAMO_RE.search(text):
        return get_license_policy('Mixamo-ToS')
    if _FAL_RE.search(text):
        return get_license_policy('fal-ToS')
    if _CMU_RE.search(text):
        return get_license_policy('CMU-Mocap')

    # 4. Attribution / OSS licenses (checked before CC0 so "not CC0" / "CC BY" don't collide).
    if _CC_BY_4_RE.search(text):
        return get_license_policy('CC-BY-4.0')
    if _CC_BY_3_RE.search(text):
        return get_license_policy('CC-BY-3.0')
    if _APACHE_2_RE.search(text):
        return get_license_policy('Apache-2.0')
    if _BSD_3_RE.search(text):
        return get_license_policy('BSD-3-Clause')
    if _MIT_RE.search(text):
        return get_license_policy('MIT')

    # 5. CC0 (avoid matching phrases like "not CC0" when no actual CC0 grant exists).
    if re.search(r'(?i)\bnot\s+cc0\b', text):
        return get_license_policy('UNKNOWN')
    if _CC0_RE.search(text):
        # If text ALSO explicitly restricts raw redistribution, do not classify as pure CC0!
        if _REDIST_RESTRICT_RE.search(text):
            rec = get_license_policy('CONFLICT')
            rec['notes'] = 'Text mentions CC0 alongside raw redistribution restrictions; flagged CONFLICT.'
            return rec
        return get_license_policy('CC0-1.0')

    return get_license_policy('UNKNOWN')


def classify_license_text(text: str | None) -> dict[str, Any]:
    """Inspect the full text of a raw License.txt / README file and classify it conservatively."""
    if text is None or not str(text).strip():
        return get_license_policy('UNKNOWN')
    body = str(text)

    if _NON_COMMERCIAL_RE.search(body):
        return get_license_policy('NON-COMMERCIAL')

    has_qal = bool(_QAL_RE.search(body))
    has_redist_restrict = bool(_REDIST_RESTRICT_RE.search(body))
    has_cc0 = bool(_CC0_RE.search(body)) and not bool(re.search(r'(?i)\bnot\s+cc0\b', body))

    if has_qal:
        return get_license_policy('QAL-1.0')
    if _CMU_RE.search(body):
        return get_license_policy('CMU-Mocap')
    if _MIXAMO_RE.search(body):
        return get_license_policy('Mixamo-ToS')
    if _FAL_RE.search(body):
        return get_license_policy('fal-ToS')

    # If the file explicitly prohibits raw redistribution without matching QAL/CMU/Mixamo/fal:
    if has_redist_restrict:
        if has_cc0:
            rec = get_license_policy('CONFLICT')
            rec['notes'] = 'License text contradicts CC0 by prohibiting raw redistribution; flagged CONFLICT.'
            return rec
        # Commercial-friendly custom prohibition vs unknown -> conservative: check if commercial is explicitly allowed
        if re.search(r'(?i)(commercial\s+(?:use|projects?|games?|films?|output)\s+(?:is\s+)?(?:allowed|permitted)|use\s+in\s+commercial)', body):
            rec = get_license_policy('QAL-1.0')
            rec['notes'] = 'License text allows commercial output but prohibits raw asset redistribution (treated conservatively as QAL-1.0 restriction level).'
            return rec
        return get_license_policy('UNKNOWN')

    if _CC_BY_4_RE.search(body):
        return get_license_policy('CC-BY-4.0')
    if _CC_BY_3_RE.search(body):
        return get_license_policy('CC-BY-3.0')
    if _APACHE_2_RE.search(body):
        return get_license_policy('Apache-2.0')
    if _BSD_3_RE.search(body):
        return get_license_policy('BSD-3-Clause')
    if _MIT_RE.search(body):
        return get_license_policy('MIT')
    if has_cc0:
        return get_license_policy('CC0-1.0')

    return get_license_policy('UNKNOWN')


def resolve_license_conflict(
    claimed: str | dict | None,
    detected_from_evidence: str | dict | None = None,
    *,
    evidence_text: str | None = None,
) -> dict[str, Any]:
    """Conservatively resolve metadata license claim against archived License.txt evidence.

    Rules:
    - Never assume CC0 when metadata and evidence disagree (whether CC0 vs QAL or QAL vs CC0).
    - If either side is non-commercial or CONFLICT -> CONFLICT (quarantined, production_allowed=False).
    - If evidence was provided and cannot be classified (UNKNOWN) while metadata claims a permissive
      license -> CONFLICT (quarantined, production_allowed=False).
    - If both sides are commercial-OK but differ -> take the stricter license & conservative flags
      (commercial_ok AND, modify_ok AND, redistribute_raw AND, attribution_required OR).
    """
    claimed_rec = classify_license_string(claimed)
    has_evidence = (evidence_text is not None) or (detected_from_evidence is not None)
    if evidence_text is not None:
        evidence_rec = classify_license_text(evidence_text)
    elif detected_from_evidence is not None:
        evidence_rec = classify_license_string(detected_from_evidence)
    else:
        evidence_rec = None

    claimed_id = claimed_rec['license_id']
    evidence_id = evidence_rec['license_id'] if evidence_rec is not None else None

    # No evidence provided: rely on claimed license (quarantine if unknown/NC/conflict).
    if not has_evidence or evidence_rec is None:
        result = copy.deepcopy(claimed_rec)
        result['claimed_license'] = claimed_id
        result['evidence_license'] = None
        result['conflict_detected'] = False
        result['resolution'] = 'metadata_only' if result['production_allowed'] else 'quarantined_unverified'
        result['quarantined'] = not result['production_allowed']
        return result

    # Check if evidence_text has raw redistribution restriction phrases even if matched permissively.
    evidence_has_redist_ban = bool(evidence_text and _REDIST_RESTRICT_RE.search(evidence_text))

    # Case 1: Either side is NON-COMMERCIAL or CONFLICT.
    if claimed_id in {'NON-COMMERCIAL', 'CONFLICT'} or evidence_id in {'NON-COMMERCIAL', 'CONFLICT'}:
        if claimed_id == 'NON-COMMERCIAL' and evidence_id == 'NON-COMMERCIAL':
            result = get_license_policy('NON-COMMERCIAL')
        else:
            result = get_license_policy('CONFLICT')
            result['notes'] = (
                f'License conflict between claimed={claimed_id} and evidence={evidence_id}; '
                'quarantined and blocked from production.'
            )
        result['claimed_license'] = claimed_id
        result['evidence_license'] = evidence_id
        result['conflict_detected'] = True
        result['resolution'] = 'quarantined_conflict'
        result['quarantined'] = True
        result['production_allowed'] = False
        result['commercial_ok'] = False
        result['redistribute_raw'] = False
        return result

    # Case 2: Evidence exists but classified as UNKNOWN -> never assume CC0!
    if evidence_id == 'UNKNOWN':
        if claimed_id == 'UNKNOWN':
            result = get_license_policy('UNKNOWN')
            result['resolution'] = 'quarantined_unknown'
            result['conflict_detected'] = False
        else:
            result = get_license_policy('CONFLICT')
            result['notes'] = (
                f'Metadata claimed {claimed_id} but archived license proof could not be verified '
                '(classified UNKNOWN); refusing to assume permissive license.'
            )
            result['resolution'] = 'quarantined_unverified_evidence'
            result['conflict_detected'] = True
        result['claimed_license'] = claimed_id
        result['evidence_license'] = evidence_id
        result['quarantined'] = True
        result['production_allowed'] = False
        result['commercial_ok'] = False
        result['redistribute_raw'] = False
        return result

    # Case 3: Claimed was UNKNOWN, evidence is valid commercial-OK.
    if claimed_id == 'UNKNOWN':
        result = copy.deepcopy(evidence_rec)
        if evidence_has_redist_ban:
            result['redistribute_raw'] = False
        result['claimed_license'] = claimed_id
        result['evidence_license'] = evidence_id
        result['conflict_detected'] = False
        result['resolution'] = 'verified_from_evidence'
        result['quarantined'] = not result['production_allowed']
        return result

    # Case 4: Exact match between claimed and evidence.
    if claimed_id == evidence_id:
        result = copy.deepcopy(evidence_rec)
        if evidence_has_redist_ban:
            result['redistribute_raw'] = False
        result['claimed_license'] = claimed_id
        result['evidence_license'] = evidence_id
        result['conflict_detected'] = False
        result['resolution'] = 'matched'
        result['quarantined'] = not result['production_allowed']
        return result

    # Case 5: Both are commercial-OK, but disagree (e.g. CC0-1.0 vs QAL-1.0 or QAL-1.0 vs CC0-1.0).
    # NEVER assume CC0 — take the stricter license & conservative flags.
    claimed_rank = _LICENSE_STRICTNESS.get(claimed_id, 100)
    evidence_rank = _LICENSE_STRICTNESS.get(evidence_id, 100)
    stricter = copy.deepcopy(claimed_rec if claimed_rank >= evidence_rank else evidence_rec)
    stricter['commercial_ok'] = bool(claimed_rec['commercial_ok'] and evidence_rec['commercial_ok'])
    stricter['modify_ok'] = bool(claimed_rec['modify_ok'] and evidence_rec['modify_ok'])
    stricter['redistribute_raw'] = bool(
        claimed_rec['redistribute_raw']
        and evidence_rec['redistribute_raw']
        and not evidence_has_redist_ban
    )
    stricter['attribution_required'] = bool(
        claimed_rec['attribution_required'] or evidence_rec['attribution_required']
    )
    stricter['production_allowed'] = bool(
        stricter['commercial_ok'] and stricter['license_id'] not in BLOCKED_LICENSE_IDS
    )
    stricter['claimed_license'] = claimed_id
    stricter['evidence_license'] = evidence_id
    stricter['conflict_detected'] = True
    stricter['resolution'] = 'conservative_stricter'
    stricter['quarantined'] = not stricter['production_allowed']
    stricter['notes'] = (
        f'Conservative resolution ({claimed_id} vs {evidence_id} -> {stricter["license_id"]}): '
        f'{stricter.get("notes", "")}'
    ).strip()
    return stricter


def resolve_multi_source_licenses(records: list[dict[str, Any]]) -> dict[str, Any]:
    """Conservatively combine multiple upstream source license classifications."""
    if not records:
        rec = get_license_policy('UNKNOWN')
        rec['quarantined'] = True
        rec['resolution'] = 'quarantined_empty_sources'
        return rec
    if len(records) == 1:
        return copy.deepcopy(records[0])

    commercial_ok = all(bool(r.get('commercial_ok')) for r in records)
    modify_ok = all(bool(r.get('modify_ok')) for r in records)
    redistribute_raw = all(bool(r.get('redistribute_raw')) for r in records)
    attribution_required = any(bool(r.get('attribution_required')) for r in records)

    stricter = max(records, key=lambda r: _LICENSE_STRICTNESS.get(str(r.get('license_id')), 100))
    if not commercial_ok:
        result = get_license_policy('CONFLICT')
        result['production_allowed'] = False
        result['quarantined'] = True
        result['resolution'] = 'quarantined_multi_source_conflict'
    else:
        result = copy.deepcopy(stricter)
        result['commercial_ok'] = commercial_ok
        result['modify_ok'] = modify_ok
        result['redistribute_raw'] = redistribute_raw
        result['attribution_required'] = attribution_required
        result['production_allowed'] = True
        result['quarantined'] = False
        result['resolution'] = 'multi_source_conservative'
    source_ids = sorted({str(r.get('license_id')) for r in records})
    result['component_licenses'] = source_ids
    result['notes'] = f'Combined multi-source licenses ({", ".join(source_ids)}); conservative permissions applied.'
    return result


def archive_license_evidence(
    pack_id: str,
    source_file: str | Path,
    *,
    evidence_dir: Path = DEFAULT_EVIDENCE_DIR,
    root_dir: Path = ROOT,
) -> dict[str, Any]:
    """Copy a raw license proof file into ``assets/licenses/evidence/<pack_id>_<filename>`` with SHA256."""
    src = Path(source_file)
    if not src.is_file():
        raise FileNotFoundError(f'License evidence file not found: {src}')
    safe_pack = re.sub(r'[^A-Za-z0-9._-]+', '_', str(pack_id)).strip('_') or 'pack'
    safe_name = re.sub(r'[^A-Za-z0-9._-]+', '_', src.name)
    evidence_dir.mkdir(parents=True, exist_ok=True)
    dest = evidence_dir / f'{safe_pack}_{safe_name}'
    digest = sha256_file(src)
    if not dest.is_file() or sha256_file(dest) != digest:
        shutil.copy2(src, dest)
    return {
        'pack_id': pack_id,
        'evidence_path': _rel_posix(dest, root_dir),
        'evidence_abs_path': dest.resolve().as_posix(),
        'original_path': _rel_posix(src, root_dir),
        'file_name': src.name,
        'bytes': dest.stat().st_size,
        'sha256': digest,
        'archived_utc': utc_now(),
    }


def load_quarantine_manifest(quarantine_dir: Path = DEFAULT_QUARANTINE_DIR) -> dict[str, Any]:
    manifest_path = Path(quarantine_dir) / 'manifest.json'
    if manifest_path.is_file():
        try:
            data = json.loads(manifest_path.read_text(encoding='utf-8'))
            if isinstance(data, dict) and isinstance(data.get('items'), list):
                return data
        except (OSError, json.JSONDecodeError):
            pass
    return {'schema_version': 1, 'updated_utc': utc_now(), 'items': []}


def save_quarantine_manifest(
    manifest: dict[str, Any],
    quarantine_dir: Path = DEFAULT_QUARANTINE_DIR,
) -> Path:
    quarantine_dir = Path(quarantine_dir)
    quarantine_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = quarantine_dir / 'manifest.json'
    manifest = copy.deepcopy(manifest)
    manifest['schema_version'] = 1
    manifest['updated_utc'] = utc_now()
    manifest['items'] = sorted(
        manifest.get('items') or [],
        key=lambda item: (str(item.get('pack_id') or ''), str(item.get('asset_path') or '')),
    )
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    return manifest_path


def quarantine_asset(
    *,
    pack_id: str,
    asset_path: str | Path,
    reason: str,
    license_id: str = 'UNKNOWN',
    claimed_license: str | None = None,
    evidence_license: str | None = None,
    quarantine_dir: Path = DEFAULT_QUARANTINE_DIR,
    root_dir: Path = ROOT,
    copy_file: bool = False,
    move_file: bool = False,
) -> dict[str, Any]:
    """Record an unknown/unverified/conflicting asset in ``assets/quarantine/manifest.json``.

    Never deletes files unless ``move_file=True`` is explicitly requested.
    """
    src = Path(asset_path)
    rel_src = _rel_posix(src, root_dir) if src.exists() else Path(asset_path).as_posix()
    digest = sha256_file(src) if src.is_file() else ''
    quarantined_copy = ''
    if (copy_file or move_file) and src.is_file():
        safe_pack = re.sub(r'[^A-Za-z0-9._-]+', '_', str(pack_id)).strip('_') or 'unknown'
        dest_dir = Path(quarantine_dir) / 'files' / safe_pack
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest = dest_dir / src.name
        if move_file:
            shutil.move(str(src), str(dest))
        else:
            shutil.copy2(src, dest)
        quarantined_copy = _rel_posix(dest, root_dir)

    entry = {
        'pack_id': str(pack_id),
        'asset_path': rel_src,
        'quarantined_file': quarantined_copy,
        'sha256': digest,
        'license_id': str(license_id),
        'claimed_license': claimed_license,
        'evidence_license': evidence_license,
        'reason': str(reason),
        'production_allowed': False,
        'quarantined_utc': utc_now(),
    }
    manifest = load_quarantine_manifest(quarantine_dir)
    items = [
        item for item in manifest['items']
        if not (item.get('pack_id') == entry['pack_id'] and item.get('asset_path') == entry['asset_path'])
    ]
    items.append(entry)
    manifest['items'] = items
    save_quarantine_manifest(manifest, quarantine_dir)
    return entry


def find_license_files(directory: str | Path) -> list[Path]:
    """Find candidate License/README files inside a pack directory, preferring explicit License files."""
    root = Path(directory)
    if not root.is_dir():
        return []
    license_hits: list[Path] = []
    readme_hits: list[Path] = []
    for path in sorted(root.rglob('*')):
        if not path.is_file():
            continue
        if _LICENSE_FILE_RE.match(path.name):
            license_hits.append(path)
        elif _README_FILE_RE.match(path.name):
            readme_hits.append(path)
    return license_hits + readme_hits


def audit_pack(
    pack_dir: str | Path,
    *,
    pack_id: str,
    claimed_license: str | dict | None = None,
    title: str = '',
    author: str = '',
    source_url: str = '',
    evidence_dir: Path = DEFAULT_EVIDENCE_DIR,
    quarantine_dir: Path = DEFAULT_QUARANTINE_DIR,
    root_dir: Path = ROOT,
    copy_to_quarantine: bool = False,
) -> dict[str, Any]:
    """Audit a single asset pack directory, archive license evidence, and quarantine if invalid."""
    pack_path = Path(pack_dir)
    license_files = find_license_files(pack_path)
    archived_evidence: list[dict[str, Any]] = []
    primary_evidence_text: str | None = None
    primary_evidence_path = ''
    primary_evidence_sha256 = ''

    # Prefer explicit License* files over README* files for conflict resolution.
    for candidate in license_files:
        archived = archive_license_evidence(pack_id, candidate, evidence_dir=evidence_dir, root_dir=root_dir)
        archived_evidence.append(archived)
        if primary_evidence_text is None:
            try:
                text = candidate.read_text(encoding='utf-8', errors='replace')
            except OSError:
                text = ''
            # If the first candidate is a README that doesn't mention any license and a later file exists, keep scanning.
            if _LICENSE_FILE_RE.match(candidate.name) or classify_license_text(text)['license_id'] != 'UNKNOWN':
                primary_evidence_text = text
                primary_evidence_path = archived['evidence_path']
                primary_evidence_sha256 = archived['sha256']

    if primary_evidence_text is None and license_files:
        first = license_files[0]
        primary_evidence_text = first.read_text(encoding='utf-8', errors='replace')
        primary_evidence_path = archived_evidence[0]['evidence_path']
        primary_evidence_sha256 = archived_evidence[0]['sha256']

    resolved = resolve_license_conflict(claimed_license, evidence_text=primary_evidence_text)

    files_inventory: list[dict[str, Any]] = []
    if pack_path.is_dir():
        for file_path in sorted(p for p in pack_path.rglob('*') if p.is_file()):
            files_inventory.append({
                'path': _rel_posix(file_path, root_dir),
                'bytes': file_path.stat().st_size,
                'sha256': sha256_file(file_path),
            })

    production_allowed = bool(
        resolved.get('production_allowed')
        and resolved.get('commercial_ok') is True
        and resolved.get('license_id') not in BLOCKED_LICENSE_IDS
    )
    quarantined = not production_allowed

    record: dict[str, Any] = {
        'pack_id': pack_id,
        'title': title or pack_id,
        'author': author or 'Unknown',
        'source_url': source_url,
        'pack_dir': _rel_posix(pack_path, root_dir) if pack_path.exists() else str(pack_path),
        'license': {
            'license_id': resolved['license_id'],
            'spdx': resolved['license_id'],
            'name': resolved.get('name', ''),
            'spdx_url': resolved.get('spdx_url', ''),
            'commercial_ok': bool(resolved['commercial_ok']),
            'modify_ok': bool(resolved['modify_ok']),
            'redistribute_raw': bool(resolved['redistribute_raw']),
            'attribution_required': bool(resolved['attribution_required']),
            'evidence_path': primary_evidence_path,
            'evidence_sha256': primary_evidence_sha256,
            'claimed_license': resolved.get('claimed_license'),
            'evidence_license': resolved.get('evidence_license'),
            'conflict_detected': bool(resolved.get('conflict_detected', False)),
            'resolution': resolved.get('resolution', ''),
            'notes': resolved.get('notes', ''),
        },
        'evidence_files': archived_evidence,
        'production_allowed': production_allowed,
        'quarantined': quarantined,
        'publish_film_ok': production_allowed,
        'publish_asset_zip_ok': bool(production_allowed and resolved['redistribute_raw']),
        'file_count': len(files_inventory),
        'files': files_inventory,
        'audited_utc': utc_now(),
    }

    if quarantined:
        quarantine_asset(
            pack_id=pack_id,
            asset_path=pack_path,
            reason=resolved.get('notes') or f'Blocked license: {resolved["license_id"]}',
            license_id=resolved['license_id'],
            claimed_license=resolved.get('claimed_license'),
            evidence_license=resolved.get('evidence_license'),
            quarantine_dir=quarantine_dir,
            root_dir=root_dir,
            copy_file=copy_to_quarantine,
        )

    return record


def check_compliance(
    manifest_items: list[dict[str, Any]],
    *,
    scenario: str = 'publish_film',
) -> dict[str, Any]:
    """Evaluate compliance for ``publish_film`` or ``publish_asset_zip``."""
    if scenario not in ('publish_film', 'publish_asset_zip'):
        raise ValueError("scenario must be 'publish_film' or 'publish_asset_zip'")

    allowed: list[dict[str, Any]] = []
    blocked: list[dict[str, Any]] = []
    required_attributions: list[dict[str, Any]] = []

    for item in manifest_items:
        if not isinstance(item, dict):
            continue
        pack_id = str(item.get('pack_id') or item.get('asset_id') or item.get('id') or 'unknown')
        lic = item.get('license') if isinstance(item.get('license'), dict) else classify_license_string(item.get('license'))
        license_id = str(lic.get('license_id') or lic.get('spdx') or 'UNKNOWN')
        commercial_ok = lic.get('commercial_ok') is True
        redistribute_raw = lic.get('redistribute_raw') is True
        attribution_required = lic.get('attribution_required') is True
        quarantined = bool(item.get('quarantined', False))
        prod_flag = item.get('production_allowed')
        if prod_flag is None:
            prod_flag = commercial_ok and license_id not in BLOCKED_LICENSE_IDS and not quarantined

        reasons: list[str] = []
        if quarantined:
            reasons.append('asset is quarantined')
        if license_id in BLOCKED_LICENSE_IDS or license_id.lower() in {'unknown', 'unspecified', 'conflict', 'non-commercial'}:
            reasons.append(f'disallowed license_id={license_id}')
        if not commercial_ok:
            reasons.append('commercial_ok is not True')
        if not prod_flag:
            reasons.append('production_allowed is False')
        if scenario == 'publish_asset_zip' and not redistribute_raw:
            reasons.append(f'redistribute_raw is False ({license_id} prohibits raw asset redistribution)')

        summary = {
            'pack_id': pack_id,
            'title': item.get('title') or pack_id,
            'license_id': license_id,
            'commercial_ok': commercial_ok,
            'redistribute_raw': redistribute_raw,
            'attribution_required': attribution_required,
            'evidence_path': lic.get('evidence_path') or '',
        }
        if reasons:
            summary['reasons'] = reasons
            blocked.append(summary)
        else:
            allowed.append(summary)
            if attribution_required:
                required_attributions.append({
                    'pack_id': pack_id,
                    'title': item.get('title') or pack_id,
                    'author': item.get('author') or lic.get('author') or 'Unknown',
                    'license_id': license_id,
                    'attribution': item.get('attribution') or lic.get('attribution') or f'{item.get("title") or pack_id} by {item.get("author") or "Unknown"} ({license_id})',
                    'source_url': item.get('source_url') or lic.get('spdx_url') or '',
                })

    return {
        'scenario': scenario,
        'checked_utc': utc_now(),
        'compliant': len(blocked) == 0,
        'allowed_count': len(allowed),
        'blocked_count': len(blocked),
        'allowed': allowed,
        'blocked': blocked,
        'required_attributions': required_attributions,
    }


def export_clean_asset_zip(
    out_zip: str | Path,
    manifest_items: list[dict[str, Any]],
    *,
    root_dir: Path = ROOT,
    include_notices: bool = True,
) -> dict[str, Any]:
    """Export a clean redistributable asset zip strictly omitting ``redistribute_raw=False`` packs.

    Embeds ``ASSET_MANIFEST.json``, applicable license evidence files under ``LICENSES/``,
    and ``THIRD_PARTY_NOTICES.md`` (for included items only).
    """
    out_path = Path(out_zip)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    compliance = check_compliance(manifest_items, scenario='publish_asset_zip')
    allowed_ids = {entry['pack_id'] for entry in compliance['allowed']}

    included_items: list[dict[str, Any]] = []
    excluded_items: list[dict[str, Any]] = []
    included_files: list[dict[str, Any]] = []
    included_licenses: list[str] = []

    with zipfile.ZipFile(out_path, 'w', compression=zipfile.ZIP_DEFLATED) as zf:
        for item in manifest_items:
            if not isinstance(item, dict):
                continue
            pack_id = str(item.get('pack_id') or item.get('asset_id') or item.get('id') or 'unknown')
            lic = item.get('license') if isinstance(item.get('license'), dict) else {}
            if pack_id not in allowed_ids or lic.get('redistribute_raw') is not True or lic.get('commercial_ok') is not True:
                excluded_items.append({
                    'pack_id': pack_id,
                    'license_id': lic.get('license_id') or lic.get('spdx') or 'UNKNOWN',
                    'redistribute_raw': bool(lic.get('redistribute_raw', False)),
                    'reason': 'excluded by publish_asset_zip compliance policy',
                })
                continue

            safe_pack = re.sub(r'[^A-Za-z0-9._-]+', '_', pack_id).strip('_') or 'pack'
            pack_files_added: list[dict[str, Any]] = []
            raw_files = item.get('files') or []
            if not raw_files and item.get('path'):
                raw_files = [{'path': item['path']}]

            seen_arcnames: set[str] = set()
            for fentry in raw_files:
                raw_p = fentry.get('path') if isinstance(fentry, dict) else str(fentry)
                if not raw_p:
                    continue
                src = Path(raw_p)
                if not src.is_absolute():
                    src = Path(root_dir) / src
                if not src.is_file():
                    continue
                arcname = f'assets/{safe_pack}/{src.name}'
                if arcname in seen_arcnames:
                    # Preserve subfolder disambiguation if duplicate basename exists
                    rel_hint = Path(raw_p).as_posix().lstrip('/').replace('..', '_')
                    arcname = f'assets/{safe_pack}/{rel_hint}'
                seen_arcnames.add(arcname)
                zf.write(src, arcname=arcname)
                frec = {
                    'arcname': arcname,
                    'source_path': _rel_posix(src, root_dir),
                    'bytes': src.stat().st_size,
                    'sha256': sha256_file(src),
                }
                pack_files_added.append(frec)
                included_files.append(frec)

            # Embed applicable license evidence files for included pack
            evidence_candidates: list[str] = []
            if lic.get('evidence_path'):
                evidence_candidates.append(str(lic['evidence_path']))
            for ev in item.get('evidence_files') or []:
                if isinstance(ev, dict) and ev.get('evidence_path'):
                    evidence_candidates.append(str(ev['evidence_path']))
            for ev_rel in dict.fromkeys(evidence_candidates):
                ev_path = Path(ev_rel)
                if not ev_path.is_absolute():
                    ev_path = Path(root_dir) / ev_path
                if ev_path.is_file():
                    lic_arc = f'LICENSES/{ev_path.name}'
                    if lic_arc not in included_licenses:
                        zf.write(ev_path, arcname=lic_arc)
                        included_licenses.append(lic_arc)

            included_items.append({
                'pack_id': pack_id,
                'title': item.get('title') or pack_id,
                'author': item.get('author') or 'Unknown',
                'source_url': item.get('source_url') or '',
                'license': lic,
                'files': pack_files_added,
            })

        bundle_manifest = {
            'schema_version': 1,
            'scenario': 'publish_asset_zip',
            'exported_utc': utc_now(),
            'included_pack_count': len(included_items),
            'excluded_pack_count': len(excluded_items),
            'included_packs': included_items,
            'excluded_packs': excluded_items,
            'embedded_licenses': included_licenses,
        }
        zf.writestr(
            'ASSET_MANIFEST.json',
            json.dumps(bundle_manifest, ensure_ascii=False, indent=2) + '\n',
        )
        if include_notices:
            notices_md = render_third_party_notices(
                {'assets': included_items, 'quarantined': [], 'generated_utc': bundle_manifest['exported_utc']},
                bundle_mode=True,
            )
            zf.writestr('THIRD_PARTY_NOTICES.md', notices_md)

    return {
        'out_zip': out_path.resolve().as_posix(),
        'sha256': sha256_file(out_path),
        'bytes': out_path.stat().st_size,
        'included_packs': [item['pack_id'] for item in included_items],
        'excluded_packs': [item['pack_id'] for item in excluded_items],
        'included_files': [f['arcname'] for f in included_files],
        'embedded_licenses': included_licenses,
    }


def _resolve_disk_path(raw_path: str, root_dir: Path) -> Path:
    p = Path(raw_path)
    return p if p.is_absolute() else (root_dir / p)


def _audit_licenses_json_entry(
    entry: dict[str, Any],
    *,
    root_dir: Path,
    evidence_dir: Path,
    quarantine_dir: Path,
) -> dict[str, Any]:
    """Audit a single entry from ``media/assets3d/licenses.json``."""
    pack_id = str(entry.get('id') or 'unknown')
    title = str(entry.get('title') or pack_id)
    author = str(entry.get('author') or 'Unknown')
    source_url = str(entry.get('source_page') or entry.get('download_page') or '')
    files = entry.get('files') if isinstance(entry.get('files'), list) else []

    # Collect existing files and find raw license proof files on disk.
    evidence_files: list[dict[str, Any]] = []
    evidence_texts: list[tuple[Path, str]] = []
    normalized_files: list[dict[str, Any]] = []

    for fitem in files:
        if not isinstance(fitem, dict) or not fitem.get('path'):
            continue
        rel_p = str(fitem['path'])
        disk_p = _resolve_disk_path(rel_p, root_dir)
        fcopy = dict(fitem)
        fcopy['exists'] = disk_p.is_file()
        normalized_files.append(fcopy)
        if disk_p.is_file() and (_LICENSE_FILE_RE.match(disk_p.name) or _README_FILE_RE.match(disk_p.name)):
            archived = archive_license_evidence(pack_id, disk_p, evidence_dir=evidence_dir, root_dir=root_dir)
            evidence_files.append(archived)
            text = disk_p.read_text(encoding='utf-8', errors='replace')
            evidence_texts.append((disk_p, text))

    # Multi-source entries (e.g., mocap_core10 combining CMU + ACCAD)
    sub_sources = entry.get('sources') if isinstance(entry.get('sources'), list) else None
    attributions: list[str] = []
    source_details: list[dict[str, Any]] = []

    if sub_sources:
        sub_resolved: list[dict[str, Any]] = []
        for src in sub_sources:
            if not isinstance(src, dict):
                continue
            src_id = str(src.get('id') or 'source')
            src_claimed = str(src.get('license') or '')
            src_text = src.get('license_text')
            res = resolve_license_conflict(src_claimed, evidence_text=src_text if src_text else None)
            sub_resolved.append(res)
            attr = str(src.get('attribution') or '').strip()
            if attr:
                attributions.append(attr)
            source_details.append({
                'id': src_id,
                'title': src.get('title') or src_id,
                'author': src.get('author') or 'Unknown',
                'source_url': src.get('source_page') or src.get('license_url') or '',
                'license_id': res['license_id'],
                'commercial_ok': res['commercial_ok'],
                'modify_ok': res['modify_ok'],
                'redistribute_raw': res['redistribute_raw'],
                'attribution_required': res['attribution_required'],
                'attribution': attr,
            })
        resolved = resolve_multi_source_licenses(sub_resolved)
        if author == 'Unknown' and source_details:
            author = '; '.join(d['author'] for d in source_details)
        if not source_url and source_details:
            source_url = source_details[0]['source_url']
    else:
        # Prefer explicit License* file over README* for conflict resolution.
        primary_text = None
        for p, text in evidence_texts:
            if _LICENSE_FILE_RE.match(p.name):
                primary_text = text
                break
        if primary_text is None and evidence_texts:
            primary_text = evidence_texts[0][1]
        claimed = entry.get('license')
        resolved = resolve_license_conflict(claimed, evidence_text=primary_text)
        if entry.get('attribution'):
            attributions.append(str(entry['attribution']))

    primary_ev_path = ''
    primary_ev_sha = ''
    for ev in evidence_files:
        if _LICENSE_FILE_RE.match(ev['file_name']):
            primary_ev_path = ev['evidence_path']
            primary_ev_sha = ev['sha256']
            break
    if not primary_ev_path and evidence_files:
        primary_ev_path = evidence_files[0]['evidence_path']
        primary_ev_sha = evidence_files[0]['sha256']

    production_allowed = bool(
        resolved.get('production_allowed')
        and resolved.get('commercial_ok') is True
        and resolved.get('license_id') not in BLOCKED_LICENSE_IDS
    )
    quarantined = not production_allowed

    record: dict[str, Any] = {
        'pack_id': pack_id,
        'title': title,
        'author': author,
        'tool': entry.get('tool') or '',
        'source_url': source_url,
        'download_page': entry.get('download_page') or source_url,
        'downloaded_utc': entry.get('downloaded_utc') or entry.get('created_utc') or '',
        'archive': entry.get('archive') or '',
        'archive_sha256': entry.get('archive_sha256') or '',
        'license': {
            'license_id': resolved['license_id'],
            'spdx': resolved['license_id'],
            'name': resolved.get('name', ''),
            'spdx_url': resolved.get('spdx_url') or entry.get('license_url') or '',
            'commercial_ok': bool(resolved['commercial_ok']),
            'modify_ok': bool(resolved['modify_ok']),
            'redistribute_raw': bool(resolved['redistribute_raw']),
            'attribution_required': bool(resolved['attribution_required']),
            'evidence_path': primary_ev_path,
            'evidence_sha256': primary_ev_sha,
            'claimed_license': resolved.get('claimed_license'),
            'evidence_license': resolved.get('evidence_license'),
            'conflict_detected': bool(resolved.get('conflict_detected', False)),
            'resolution': resolved.get('resolution', ''),
            'notes': resolved.get('notes', ''),
        },
        'attribution': ' '.join(attributions),
        'evidence_files': evidence_files,
        'sources': source_details,
        'production_allowed': production_allowed,
        'quarantined': quarantined,
        'publish_film_ok': production_allowed,
        'publish_asset_zip_ok': bool(production_allowed and resolved['redistribute_raw']),
        'file_count': len(normalized_files),
        'files': normalized_files,
    }
    if entry.get('rejected_sources'):
        record['rejected_sources'] = entry['rejected_sources']

    if quarantined:
        quarantine_asset(
            pack_id=pack_id,
            asset_path=entry.get('archive') or (normalized_files[0]['path'] if normalized_files else pack_id),
            reason=resolved.get('notes') or f'Disallowed license {resolved["license_id"]}',
            license_id=resolved['license_id'],
            claimed_license=resolved.get('claimed_license'),
            evidence_license=resolved.get('evidence_license'),
            quarantine_dir=quarantine_dir,
            root_dir=root_dir,
            copy_file=False,
        )

    return record


# Blender build output is ephemeral and is not an asset source pack.
_SKIP_WORKSPACE_PACK_DIRS = frozenset({'licenses', 'quarantine', 'raw', 'cache'})
# Meshes under these directories are registered per file, not as one License.txt pack.
_REGISTRY_BACKED_DIR_NAMES = frozenset({'approved'})
_UNVERIFIED_LICENSE_TOKENS = frozenset({
    'unknown', 'unspecified', 'conflict', 'non-commercial', 'none', 'n/a', '',
})


def registry_asset_entries(doc: dict[str, Any]) -> list[dict[str, Any]]:
    """Return registry asset records whether ``assets`` is a list or a map."""
    if not isinstance(doc, dict):
        return []
    assets = doc.get('assets')
    if isinstance(assets, dict):
        return [item for item in assets.values() if isinstance(item, dict)]
    if isinstance(assets, list):
        return [item for item in assets if isinstance(item, dict)]
    return []


def _asset_lookup_keys(path: Path, root_dir: Path) -> set[str]:
    keys = {_rel_posix(path, root_dir).casefold()}
    try:
        keys.add(path.resolve().as_posix().casefold())
    except OSError:
        keys.add(path.as_posix().casefold())
    return keys


def index_registry_assets(doc: dict[str, Any], root_dir: Path) -> dict[str, dict[str, Any]]:
    """Map case-folded path keys to registry asset records."""
    index: dict[str, dict[str, Any]] = {}
    for item in registry_asset_entries(doc):
        raw = str(item.get('path') or '').strip()
        if not raw:
            continue
        disk = _resolve_disk_path(raw, root_dir)
        for key in _asset_lookup_keys(disk, root_dir):
            index[key] = item
    return index


def lookup_registry_asset(
    index: dict[str, dict[str, Any]],
    file_path: Path,
    root_dir: Path,
) -> dict[str, Any] | None:
    for key in _asset_lookup_keys(file_path, root_dir):
        item = index.get(key)
        if item is not None:
            return item
    return None


def registry_entry_is_verified(item: dict[str, Any], root_dir: Path) -> bool:
    """True only when a registry record is commercial, identifiable, and evidenced.

    ``UNKNOWN``, ``unspecified``, and ``CONFLICT`` never qualify. ``commercial_ok``
    must be literally true, and ``evidence_path`` must point at a file on disk.
    """
    lic = item.get('license') if isinstance(item.get('license'), dict) else {}
    raw_id = str(lic.get('license_id') or lic.get('spdx') or '').strip()
    if raw_id.lower() in _UNVERIFIED_LICENSE_TOKENS:
        return False
    if lic.get('commercial_ok') is not True:
        return False
    classified = classify_license_string(lic)
    license_id = str(classified.get('license_id') or '')
    if license_id in BLOCKED_LICENSE_IDS or license_id.lower() in _UNVERIFIED_LICENSE_TOKENS:
        return False
    if classified.get('commercial_ok') is not True:
        return False
    evidence = str(lic.get('evidence_path') or '').strip()
    if not evidence:
        return False
    return _resolve_disk_path(evidence, root_dir).is_file()


def directory_is_registry_backed(
    directory: Path,
    index: dict[str, dict[str, Any]],
    root_dir: Path,
) -> bool:
    """True for ``assets/approved`` and any directory that holds registry meshes."""
    if directory.name.casefold() in _REGISTRY_BACKED_DIR_NAMES:
        return True
    prefix = _rel_posix(directory, root_dir).casefold().rstrip('/') + '/'
    for key in index:
        # Absolute lookup keys are only for file matching; prefix tests use repo-relative paths.
        if ':/' in key or key.startswith('/'):
            continue
        if key.startswith(prefix):
            return True
    return False


def _registry_evidence_on_disk(
    lic_meta: dict[str, Any],
    resolved: dict[str, Any],
    *,
    evidence_dir: Path,
    root_dir: Path,
) -> tuple[str, str]:
    """Return ``(relative evidence path, sha256)`` when the proof file exists."""
    candidates: list[Path] = []
    raw_evidence = str(lic_meta.get('evidence_path') or '').strip()
    if raw_evidence:
        candidates.append(_resolve_disk_path(raw_evidence, root_dir))
    if resolved.get('license_id') == 'CC0-1.0' and 'quaternius' in str(lic_meta.get('author') or '').lower():
        candidates.append(evidence_dir / 'quaternius_universal_base_characters_License_Standard.txt')
    for candidate in candidates:
        if candidate.is_file():
            return _rel_posix(candidate, root_dir), sha256_file(candidate)
    return '', ''


def _paths_match(left: str, right: str) -> bool:
    return str(left or '').replace('\\', '/').casefold() == str(right or '').replace('\\', '/').casefold()


def _record_blocks_path(record: dict[str, Any], rel_path: str) -> bool:
    if record.get('production_allowed'):
        return False
    for item in record.get('files') or []:
        if isinstance(item, dict) and _paths_match(str(item.get('path') or ''), rel_path):
            return True
    return False


def drop_quarantine_pack(pack_id: str, quarantine_dir: Path) -> None:
    """Remove a superseded coarse pack from the quarantine manifest."""
    manifest = load_quarantine_manifest(quarantine_dir)
    items = list(manifest.get('items') or [])
    kept = [item for item in items if item.get('pack_id') != pack_id]
    if len(kept) == len(items):
        return
    manifest['items'] = kept
    save_quarantine_manifest(manifest, quarantine_dir)


def _unverified_asset_record(
    file_path: Path,
    *,
    pack_id: str,
    root_dir: Path,
    reason: str,
) -> dict[str, Any]:
    rel_p = _rel_posix(file_path, root_dir)
    resolved = get_license_policy('UNKNOWN')
    return {
        'pack_id': pack_id,
        'title': f'Unverified Asset: {file_path.name}',
        'author': 'Unknown',
        'tool': 'workspace_scan',
        'source_url': '',
        'downloaded_utc': '',
        'license': {
            'license_id': 'UNKNOWN',
            'spdx': 'UNKNOWN',
            'name': resolved['name'],
            'spdx_url': '',
            'commercial_ok': False,
            'modify_ok': False,
            'redistribute_raw': False,
            'attribution_required': True,
            'evidence_path': '',
            'evidence_sha256': '',
            'claimed_license': 'UNKNOWN',
            'evidence_license': None,
            'conflict_detected': False,
            'resolution': 'quarantined_unverified_file',
            'notes': reason,
        },
        'attribution': '',
        'evidence_files': [],
        'production_allowed': False,
        'quarantined': True,
        'publish_film_ok': False,
        'publish_asset_zip_ok': False,
        'file_count': 1,
        'files': [{
            'path': rel_p,
            'bytes': file_path.stat().st_size if file_path.is_file() else 0,
            'sha256': sha256_file(file_path) if file_path.is_file() else '',
            'exists': file_path.is_file(),
        }],
    }


def audit_registry_backed_directory(
    directory: Path,
    *,
    registry_index: dict[str, dict[str, Any]],
    audited_records: list[dict[str, Any]],
    tracked_file_paths: set[str],
    tracked_pack_ids: set[str],
    root_dir: Path,
    quarantine_dir: Path,
) -> None:
    """Classify each asset file on its own registry evidence.

    Verified meshes stay on their registry records. An untracked or unverified
    file is quarantined alone and does not mark sibling CC0 meshes UNKNOWN.
    """
    reason = (
        'Untracked or unverified asset file inside a registry-backed directory; '
        'quarantined individually so verified sibling meshes stay production-allowed.'
    )
    for file_path in sorted(path for path in directory.rglob('*') if path.is_file()):
        if file_path.suffix.lower() not in _ASSET_EXTENSIONS:
            continue
        rel_p = _rel_posix(file_path, root_dir)
        entry = lookup_registry_asset(registry_index, file_path, root_dir)
        if entry is not None and registry_entry_is_verified(entry, root_dir):
            tracked_file_paths.add(rel_p)
            continue
        if any(_record_blocks_path(record, rel_p) for record in audited_records):
            tracked_file_paths.add(rel_p)
            continue
        relative_stem = file_path.relative_to(directory).with_suffix('').as_posix()
        pack_id = 'unverified_' + re.sub(
            r'[^A-Za-z0-9._-]+',
            '_',
            f'{directory.name}_{relative_stem}',
        )
        if pack_id in tracked_pack_ids:
            digest = sha256_file(file_path)[:8] if file_path.is_file() else 'dup'
            pack_id = f'{pack_id}_{digest}'
        record = _unverified_asset_record(
            file_path,
            pack_id=pack_id,
            root_dir=root_dir,
            reason=reason,
        )
        audited_records.append(record)
        tracked_pack_ids.add(pack_id)
        tracked_file_paths.add(rel_p)
        quarantine_asset(
            pack_id=pack_id,
            asset_path=rel_p,
            reason=reason,
            license_id='UNKNOWN',
            claimed_license='UNKNOWN',
            quarantine_dir=quarantine_dir,
            root_dir=root_dir,
            copy_file=False,
        )


def audit_workspace(
    *,
    root_dir: Path = ROOT,
    media_assets_dir: Path | None = None,
    assets_dir: Path | None = None,
    evidence_dir: Path | None = None,
    quarantine_dir: Path | None = None,
    out_json: Path | None = None,
    out_notices: Path | None = None,
    write_outputs: bool = True,
) -> dict[str, Any]:
    """Audit all known assets in ``media/assets3d/`` and ``assets/``, archive evidence, and write reports.

    Never modifies or deletes any existing asset files in ``media/assets3d/``.
    """
    root_dir = Path(root_dir)
    media_dir = Path(media_assets_dir) if media_assets_dir is not None else (root_dir / 'media' / 'assets3d')
    assets_root = Path(assets_dir) if assets_dir is not None else (root_dir / 'assets')
    ev_dir = Path(evidence_dir) if evidence_dir is not None else (assets_root / 'licenses' / 'evidence')
    q_dir = Path(quarantine_dir) if quarantine_dir is not None else (assets_root / 'quarantine')
    json_path = Path(out_json) if out_json is not None else (root_dir / 'ASSET_LICENSES.json')
    notices_path = Path(out_notices) if out_notices is not None else (root_dir / 'THIRD_PARTY_NOTICES.md')

    audited_records: list[dict[str, Any]] = []
    tracked_file_paths: set[str] = set()
    tracked_pack_ids: set[str] = set()

    # 1. Audit all packs recorded in media/assets3d/licenses.json
    licenses_json_path = media_dir / 'licenses.json'
    if licenses_json_path.is_file():
        doc = json.loads(licenses_json_path.read_text(encoding='utf-8'))
        for entry in doc.get('assets') or []:
            if not isinstance(entry, dict):
                continue
            rec = _audit_licenses_json_entry(
                entry,
                root_dir=root_dir,
                evidence_dir=ev_dir,
                quarantine_dir=q_dir,
            )
            audited_records.append(rec)
            tracked_pack_ids.add(rec['pack_id'])
            for fitem in rec.get('files') or []:
                if isinstance(fitem, dict) and fitem.get('path'):
                    p = _resolve_disk_path(str(fitem['path']), root_dir)
                    tracked_file_paths.add(_rel_posix(p, root_dir))
            if rec.get('archive'):
                p = _resolve_disk_path(str(rec['archive']), root_dir)
                tracked_file_paths.add(_rel_posix(p, root_dir))

    # 2. Audit entries in media/assets3d/registry.json not already covered by licenses.json.
    #    The same index is reused so registry-backed directories are classified per file.
    registry_json_path = media_dir / 'registry.json'
    registry_doc: dict[str, Any] = {}
    if registry_json_path.is_file():
        loaded_registry = json.loads(registry_json_path.read_text(encoding='utf-8'))
        if not isinstance(loaded_registry, dict):
            raise ValueError(f'registry.json must be an object: {registry_json_path}')
        registry_doc = loaded_registry
    registry_index = index_registry_assets(registry_doc, root_dir)
    if registry_json_path.is_file():
        for item in registry_asset_entries(registry_doc):
            if not isinstance(item, dict):
                continue
            asset_id = str(item.get('asset_id') or '')
            raw_path = str(item.get('path') or '')
            disk_p = _resolve_disk_path(raw_path, root_dir) if raw_path else None
            rel_p = _rel_posix(disk_p, root_dir) if disk_p else raw_path
            if rel_p in tracked_file_paths:
                continue
            lic_meta = item.get('license') if isinstance(item.get('license'), dict) else {}
            # Check if registry explicitly states spdx/license_id.
            resolved = classify_license_string(lic_meta)
            # If registry left spdx='unspecified' for a fal.ai-derived asset, surface it transparently as UNKNOWN/quarantined!
            production_allowed = bool(
                resolved['production_allowed']
                and resolved['commercial_ok'] is True
                and resolved['license_id'] not in BLOCKED_LICENSE_IDS
            )
            ev_path, ev_sha = _registry_evidence_on_disk(
                lic_meta,
                resolved,
                evidence_dir=ev_dir,
                root_dir=root_dir,
            )

            pack_id = f'registry_{asset_id}'
            rec = {
                'pack_id': pack_id,
                'title': f'Registry Asset: {asset_id}',
                'author': str(lic_meta.get('author') or 'Unknown'),
                'tool': 'asset_registry',
                'source_url': str(lic_meta.get('uri') or ''),
                'downloaded_utc': str(item.get('registered_at') or ''),
                'license': {
                    'license_id': resolved['license_id'],
                    'spdx': resolved['license_id'],
                    'name': resolved['name'],
                    'spdx_url': resolved['spdx_url'] or str(lic_meta.get('uri') or ''),
                    'commercial_ok': bool(resolved['commercial_ok']),
                    'modify_ok': bool(resolved['modify_ok']),
                    'redistribute_raw': bool(resolved['redistribute_raw']),
                    'attribution_required': bool(resolved['attribution_required']),
                    'evidence_path': ev_path,
                    'evidence_sha256': ev_sha,
                    'claimed_license': str(lic_meta.get('spdx') or 'unspecified'),
                    'evidence_license': resolved['license_id'] if ev_path else None,
                    'conflict_detected': False,
                    'resolution': 'registry_verified' if production_allowed else 'quarantined_unspecified_registry_license',
                    'notes': str(lic_meta.get('notes') or resolved['notes']),
                },
                'attribution': '',
                'evidence_files': [],
                'production_allowed': production_allowed,
                'quarantined': not production_allowed,
                'publish_film_ok': production_allowed,
                'publish_asset_zip_ok': bool(production_allowed and resolved['redistribute_raw']),
                'file_count': 1 if disk_p and disk_p.is_file() else 0,
                'files': [{
                    'path': rel_p,
                    'bytes': disk_p.stat().st_size if disk_p and disk_p.is_file() else int(item.get('bytes') or 0),
                    'sha256': sha256_file(disk_p) if disk_p and disk_p.is_file() else str(item.get('sha256') or ''),
                    'exists': bool(disk_p and disk_p.is_file()),
                }],
            }
            audited_records.append(rec)
            tracked_pack_ids.add(pack_id)
            tracked_file_paths.add(rel_p)
            if not production_allowed:
                quarantine_asset(
                    pack_id=pack_id,
                    asset_path=rel_p,
                    reason=f'Registry entry has unverified/unspecified license ({lic_meta.get("spdx")!r}); notes: {lic_meta.get("notes", "")}',
                    license_id=resolved['license_id'],
                    claimed_license=str(lic_meta.get('spdx') or 'unspecified'),
                    quarantine_dir=q_dir,
                    root_dir=root_dir,
                    copy_file=False,
                )

    # 3. Audit additional asset packs under assets/.
    #    Skip the Blender cache. Registry-backed directories (assets/approved, and any
    #    directory whose files are individually tracked) are classified per mesh so a
    #    missing folder License.txt cannot mark verified CC0 files UNKNOWN.
    if assets_root.is_dir():
        for child in sorted(path for path in assets_root.iterdir() if path.is_dir()):
            if child.name in _SKIP_WORKSPACE_PACK_DIRS:
                if child.name == 'cache':
                    drop_quarantine_pack(f'assets_{child.name}', q_dir)
                continue
            if child.name == 'purchased':
                for subpack in sorted(path for path in child.iterdir() if path.is_dir()):
                    pid = f'purchased_{subpack.name}'
                    if pid in tracked_pack_ids:
                        continue
                    if directory_is_registry_backed(subpack, registry_index, root_dir):
                        audit_registry_backed_directory(
                            subpack,
                            registry_index=registry_index,
                            audited_records=audited_records,
                            tracked_file_paths=tracked_file_paths,
                            tracked_pack_ids=tracked_pack_ids,
                            root_dir=root_dir,
                            quarantine_dir=q_dir,
                        )
                        drop_quarantine_pack(pid, q_dir)
                        continue
                    has_assets = any(
                        path.is_file() and path.suffix.lower() in _ASSET_EXTENSIONS
                        for path in subpack.rglob('*')
                    )
                    if not has_assets:
                        continue
                    rec = audit_pack(
                        subpack,
                        pack_id=pid,
                        claimed_license=None,
                        evidence_dir=ev_dir,
                        quarantine_dir=q_dir,
                        root_dir=root_dir,
                    )
                    audited_records.append(rec)
                    tracked_pack_ids.add(pid)
                    for fitem in rec.get('files') or []:
                        tracked_file_paths.add(fitem['path'])
                continue

            if directory_is_registry_backed(child, registry_index, root_dir):
                audit_registry_backed_directory(
                    child,
                    registry_index=registry_index,
                    audited_records=audited_records,
                    tracked_file_paths=tracked_file_paths,
                    tracked_pack_ids=tracked_pack_ids,
                    root_dir=root_dir,
                    quarantine_dir=q_dir,
                )
                drop_quarantine_pack(f'assets_{child.name}', q_dir)
                continue

            has_assets = any(
                path.is_file() and path.suffix.lower() in _ASSET_EXTENSIONS
                for path in child.rglob('*')
            )
            if not has_assets:
                continue
            pid = f'assets_{child.name}'
            if pid in tracked_pack_ids:
                continue
            rec = audit_pack(
                child,
                pack_id=pid,
                claimed_license=None,
                evidence_dir=ev_dir,
                quarantine_dir=q_dir,
                root_dir=root_dir,
            )
            audited_records.append(rec)
            tracked_pack_ids.add(pid)
            for fitem in rec.get('files') or []:
                tracked_file_paths.add(fitem['path'])

    # 4. Detect untracked 3D/audio asset files under media/assets3d/ without license metadata
    if media_dir.is_dir():
        for file_path in sorted(media_dir.rglob('*')):
            if not file_path.is_file():
                continue
            if file_path.suffix.lower() not in _ASSET_EXTENSIONS:
                continue
            rel_p = _rel_posix(file_path, root_dir)
            if rel_p in tracked_file_paths:
                continue
            # Check for sidecar .license.json
            sidecar = file_path.with_suffix('.license.json')
            sidecar_data = None
            if sidecar.is_file():
                try:
                    sidecar_data = json.loads(sidecar.read_text(encoding='utf-8'))
                except (OSError, json.JSONDecodeError):
                    sidecar_data = None
            resolved = classify_license_string(sidecar_data)
            production_allowed = bool(
                resolved['production_allowed']
                and resolved['commercial_ok'] is True
                and resolved['license_id'] not in BLOCKED_LICENSE_IDS
            )
            pid = 'untracked_' + re.sub(r'[^A-Za-z0-9._-]+', '_', file_path.relative_to(media_dir).with_suffix('').as_posix())
            rec = {
                'pack_id': pid,
                'title': f'Untracked Asset: {file_path.name}',
                'author': str((sidecar_data or {}).get('author') or 'Unknown'),
                'tool': 'workspace_scan',
                'source_url': str((sidecar_data or {}).get('uri') or (sidecar_data or {}).get('url') or ''),
                'downloaded_utc': '',
                'license': {
                    'license_id': resolved['license_id'],
                    'spdx': resolved['license_id'],
                    'name': resolved['name'],
                    'spdx_url': resolved['spdx_url'],
                    'commercial_ok': bool(resolved['commercial_ok']),
                    'modify_ok': bool(resolved['modify_ok']),
                    'redistribute_raw': bool(resolved['redistribute_raw']),
                    'attribution_required': bool(resolved['attribution_required']),
                    'evidence_path': _rel_posix(sidecar, root_dir) if sidecar.is_file() else '',
                    'evidence_sha256': sha256_file(sidecar) if sidecar.is_file() else '',
                    'claimed_license': resolved['license_id'],
                    'evidence_license': None,
                    'conflict_detected': False,
                    'resolution': 'sidecar_verified' if production_allowed else 'quarantined_untracked_no_license',
                    'notes': resolved['notes'] if production_allowed else 'Asset file present on disk without verified license entry in licenses.json, registry.json, or sidecar .license.json.',
                },
                'attribution': '',
                'evidence_files': [],
                'production_allowed': production_allowed,
                'quarantined': not production_allowed,
                'publish_film_ok': production_allowed,
                'publish_asset_zip_ok': bool(production_allowed and resolved['redistribute_raw']),
                'file_count': 1,
                'files': [{
                    'path': rel_p,
                    'bytes': file_path.stat().st_size,
                    'sha256': sha256_file(file_path),
                    'exists': True,
                }],
            }
            audited_records.append(rec)
            tracked_file_paths.add(rel_p)
            if not production_allowed:
                quarantine_asset(
                    pack_id=pid,
                    asset_path=rel_p,
                    reason='Untracked asset file with no verified license provenance',
                    license_id='UNKNOWN',
                    claimed_license='UNKNOWN',
                    quarantine_dir=q_dir,
                    root_dir=root_dir,
                    copy_file=False,
                )

    film_check = check_compliance(audited_records, scenario='publish_film')
    zip_check = check_compliance(audited_records, scenario='publish_asset_zip')
    quarantined_items = [r for r in audited_records if r.get('quarantined')]

    license_counts: dict[str, int] = {}
    for rec in audited_records:
        lid = rec['license']['license_id']
        license_counts[lid] = license_counts.get(lid, 0) + 1

    report = {
        'schema_version': 1,
        'generated_utc': utc_now(),
        'policy_version': 'M7.1',
        'summary': {
            'total_packs': len(audited_records),
            'production_allowed_count': sum(1 for r in audited_records if r['production_allowed']),
            'quarantined_count': len(quarantined_items),
            'publish_film_allowed': film_check['allowed_count'],
            'publish_film_blocked': film_check['blocked_count'],
            'publish_asset_zip_allowed': zip_check['allowed_count'],
            'publish_asset_zip_blocked': zip_check['blocked_count'],
            'license_breakdown': dict(sorted(license_counts.items())),
        },
        'compliance_scenarios': {
            'publish_film': {
                'compliant': film_check['compliant'],
                'allowed_packs': [x['pack_id'] for x in film_check['allowed']],
                'blocked_packs': [x['pack_id'] for x in film_check['blocked']],
                'required_attributions': film_check['required_attributions'],
            },
            'publish_asset_zip': {
                'compliant': zip_check['compliant'],
                'allowed_packs': [x['pack_id'] for x in zip_check['allowed']],
                'blocked_packs': [x['pack_id'] for x in zip_check['blocked']],
                'required_attributions': zip_check['required_attributions'],
            },
        },
        'assets': audited_records,
        'quarantined': [
            {
                'pack_id': r['pack_id'],
                'title': r['title'],
                'license_id': r['license']['license_id'],
                'reason': r['license']['notes'],
                'files': [f['path'] for f in r.get('files') or []],
            }
            for r in quarantined_items
        ],
    }

    if write_outputs:
        json_path.parent.mkdir(parents=True, exist_ok=True)
        json_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        notices_md = render_third_party_notices(report, bundle_mode=False)
        notices_path.parent.mkdir(parents=True, exist_ok=True)
        notices_path.write_text(notices_md, encoding='utf-8')

    return report


def render_third_party_notices(audit_report: dict[str, Any], *, bundle_mode: bool = False) -> str:
    """Generate clean Markdown ``THIRD_PARTY_NOTICES.md`` from an audit report."""
    assets = audit_report.get('assets') or []
    generated_utc = audit_report.get('generated_utc') or utc_now()

    lines: list[str] = [
        '# Third-Party Asset Notices & License Compliance',
        '',
        f'Generated: `{generated_utc}`  ',
        'Policy: SoundBookWorker M7.1 Open Asset & License Compliance System',
        '',
    ]

    if bundle_mode:
        lines.extend([
            '> This bundle was exported by `export_clean_asset_zip` under the `publish_asset_zip` policy.',
            '> All assets included below have verified `commercial_ok=true` and `redistribute_raw=true`.',
            '',
        ])
    else:
        summary = audit_report.get('summary') or {}
        lines.extend([
            '## Compliance Summary',
            '',
            f'- Total audited entries: **{summary.get("total_packs", len(assets))}**',
            f'- Production allowed (`publish_film`): **{summary.get("publish_film_allowed", 0)}**',
            f'- Raw redistributable (`publish_asset_zip`): **{summary.get("publish_asset_zip_allowed", 0)}**',
            f'- Quarantined / blocked: **{summary.get("quarantined_count", 0)}**',
            '',
        ])

    # Section 1: Required Attributions
    attributions: list[str] = []
    for rec in assets:
        if not rec.get('production_allowed', True):
            continue
        lic = rec.get('license') or {}
        if rec.get('sources'):
            for src in rec['sources']:
                if src.get('attribution_required') or src.get('attribution'):
                    attr_text = src.get('attribution') or f'{src.get("title")} by {src.get("author")} ({src.get("license_id")})'
                    attributions.append(
                        f'- **{src.get("title")}** (`{src.get("license_id")}`) — {src.get("author")}  \n'
                        f'  Required notice: _{attr_text}_  \n'
                        f'  Source: {src.get("source_url") or "N/A"}'
                    )
        elif lic.get('attribution_required'):
            attr_text = rec.get('attribution') or f'{rec.get("title")} by {rec.get("author")} ({lic.get("license_id")})'
            attributions.append(
                f'- **{rec.get("title")}** (`{lic.get("license_id")}`) — {rec.get("author")}  \n'
                f'  Required notice: _{attr_text}_  \n'
                f'  Source: {rec.get("source_url") or "N/A"}'
            )

    lines.append('## Required Attributions')
    lines.append('')
    if attributions:
        lines.extend(attributions)
    else:
        lines.append('_No mandatory attribution notices for the included assets._')
    lines.append('')

    # Section 2: Verified Production Assets (CC0 / CC-BY / OSS / QAL / Mixamo / fal-ToS / CMU)
    lines.append('## Verified Asset Packs & Provenance')
    lines.append('')
    lines.append('| Pack ID | Title | Author | License | Commercial | Redistribute Raw | Attribution | Evidence |')
    lines.append('| --- | --- | --- | --- | :---: | :---: | :---: | --- |')
    for rec in assets:
        if not rec.get('production_allowed', True):
            continue
        lic = rec.get('license') or {}
        ev = lic.get('evidence_path') or 'metadata/ToS'
        lines.append(
            f'| `{rec.get("pack_id")}` | {rec.get("title")} | {rec.get("author")} | '
            f'`{lic.get("license_id")}` | {"Yes" if lic.get("commercial_ok") else "No"} | '
            f'{"Yes" if lic.get("redistribute_raw") else "No"} | '
            f'{"Yes" if lic.get("attribution_required") else "No"} | `{ev}` |'
        )
    lines.append('')

    # Section 3: Non-Redistributable Assets (publish_film OK, publish_asset_zip EXCLUDED)
    non_redist = [
        r for r in assets
        if r.get('production_allowed') and not (r.get('license') or {}).get('redistribute_raw')
    ]
    if non_redist and not bundle_mode:
        lines.append('## Film-Only Assets (Excluded from `publish_asset_zip`)')
        lines.append('')
        lines.append('These assets are permitted for commercial rendered video output (`publish_film`), '
                     'but MUST NOT be redistributed as raw files in distributable asset zips:')
        lines.append('')
        for rec in non_redist:
            lic = rec.get('license') or {}
            lines.append(f'- `{rec["pack_id"]}` — `{lic.get("license_id")}` ({lic.get("notes") or "raw redistribution prohibited"})')
        lines.append('')

    # Section 4: Quarantined / Unverified Assets
    quarantined = [r for r in assets if r.get('quarantined') or not r.get('production_allowed', True)]
    if quarantined and not bundle_mode:
        lines.append('## Quarantined / Blocked Assets (`production_allowed = false`)')
        lines.append('')
        lines.append('The following files lack verified commercial license provenance or have unresolved conflicts '
                     'and are blocked from production until audited and properly licensed:')
        lines.append('')
        for rec in quarantined:
            lic = rec.get('license') or {}
            fpaths = ', '.join(f'`{f["path"]}`' for f in (rec.get('files') or [])[:3])
            lines.append(f'- `{rec["pack_id"]}` (`{lic.get("license_id")}`): {lic.get("notes") or "unverified"} — {fpaths}')
        lines.append('')

    # Section 5: License Evidence Archive Hashes
    ev_rows: list[tuple[str, str, str]] = []
    for rec in assets:
        for ev in rec.get('evidence_files') or []:
            ev_rows.append((rec['pack_id'], ev['evidence_path'], ev['sha256']))
    if ev_rows:
        lines.append('## Archived License Proof Files (SHA256)')
        lines.append('')
        lines.append('| Pack ID | Evidence Path | SHA256 |')
        lines.append('| --- | --- | --- |')
        for pid, evp, digest in ev_rows:
            lines.append(f'| `{pid}` | `{evp}` | `{digest}` |')
        lines.append('')

    return '\n'.join(lines).rstrip() + '\n'


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description='M7.1 Open Asset & License Compliance Audit CLI')
    sub = parser.add_subparsers(dest='command')

    audit_p = sub.add_parser('audit', help='Audit media/assets3d and assets/ and write root license reports')
    audit_p.add_argument('--root', type=Path, default=ROOT)
    audit_p.add_argument('--out-json', type=Path, default=None)
    audit_p.add_argument('--out-notices', type=Path, default=None)

    check_p = sub.add_parser('check', help='Run compliance check for publish_film or publish_asset_zip')
    check_p.add_argument('--scenario', choices=('publish_film', 'publish_asset_zip'), default='publish_film')
    check_p.add_argument('--manifest', type=Path, default=DEFAULT_ASSET_LICENSES_JSON)

    export_p = sub.add_parser('export-zip', help='Export a clean redistributable asset zip')
    export_p.add_argument('--out', type=Path, required=True)
    export_p.add_argument('--manifest', type=Path, default=DEFAULT_ASSET_LICENSES_JSON)
    export_p.add_argument('--root', type=Path, default=ROOT)

    pack_p = sub.add_parser('audit-pack', help='Audit a single local asset pack directory')
    pack_p.add_argument('pack_dir', type=Path)
    pack_p.add_argument('--pack-id', required=True)
    pack_p.add_argument('--claimed-license', default=None)
    pack_p.add_argument('--title', default='')
    pack_p.add_argument('--author', default='')
    pack_p.add_argument('--source-url', default='')

    args = parser.parse_args(argv)
    cmd = args.command or 'audit'

    if cmd == 'audit':
        report = audit_workspace(
            root_dir=getattr(args, 'root', ROOT),
            out_json=getattr(args, 'out_json', None),
            out_notices=getattr(args, 'out_notices', None),
            write_outputs=True,
        )
        sys.stdout.write(json.dumps(report['summary'], ensure_ascii=False, indent=2) + '\n')
        return 0

    if cmd == 'check':
        if not args.manifest.is_file():
            sys.stderr.write(f'Manifest not found: {args.manifest}\n')
            return 2
        doc = json.loads(args.manifest.read_text(encoding='utf-8'))
        items = doc.get('assets') if isinstance(doc, dict) else doc
        res = check_compliance(items or [], scenario=args.scenario)
        sys.stdout.write(json.dumps(res, ensure_ascii=False, indent=2) + '\n')
        return 0 if res['compliant'] else 1

    if cmd == 'export-zip':
        if not args.manifest.is_file():
            sys.stderr.write(f'Manifest not found: {args.manifest}\n')
            return 2
        doc = json.loads(args.manifest.read_text(encoding='utf-8'))
        items = doc.get('assets') if isinstance(doc, dict) else doc
        res = export_clean_asset_zip(args.out, items or [], root_dir=args.root)
        sys.stdout.write(json.dumps(res, ensure_ascii=False, indent=2) + '\n')
        return 0

    if cmd == 'audit-pack':
        res = audit_pack(
            args.pack_dir,
            pack_id=args.pack_id,
            claimed_license=args.claimed_license,
            title=args.title,
            author=args.author,
            source_url=args.source_url,
        )
        sys.stdout.write(json.dumps(res, ensure_ascii=False, indent=2) + '\n')
        return 0 if res['production_allowed'] else 1

    return 2


if __name__ == '__main__':
    sys.exit(main())
