#!/usr/bin/env python3
"""M7.1 Safe Open Asset Fetcher & Purchased Pack Importer.

Reads ``configs/asset_sources.json`` (with a built-in M7.1 fallback catalog if the
config file is not yet present on disk), downloads open-licensed asset packs with
SHA256 caching, HTTP ``Range`` resume, exponential backoff retry, Zip-Slip &
Zip-Bomb defense, untrusted ``.py`` script blocking, and automatic
``license_audit`` verification + evidence archiving.

Kenney packs use the site's own ``/download-link/<hex>`` button: ``assets/<slug>``
taken from ``source_url`` is hex-encoded (``.../assets/space-station-kit`` becomes
``assets/space-station-kit``). itch.io free packs use the public ``download_url``
then ``file/<upload>`` form. Archives land in ``assets/raw/``; safe extracts land
in ``assets/normalized/<pack_id>/``.

Never bypasses captchas, logins, or paywalls. For manual or paid packs, prints
clear instructions to place the archive or folder in ``assets/purchased/<pack_id>/``
and import via ``--import-purchased``.

CLI::

    python tools/m7/fetch_assets.py --list
    python tools/m7/fetch_assets.py --pack kenney_space_kit
    python tools/m7/fetch_assets.py --pack polyhaven_api --query "studio_small_09"
    python tools/m7/fetch_assets.py --import-purchased my_purchased_pack
    python tools/m7/fetch_assets.py --offline --pack kenney_space_kit
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import posixpath
import re
import shutil
import sys
import time
import warnings
import zipfile
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.m7.license_audit import (  # noqa: E402
    DEFAULT_EVIDENCE_DIR,
    DEFAULT_QUARANTINE_DIR,
    audit_pack,
    quarantine_asset,
    sha256_file,
    utc_now,
)

DEFAULT_SOURCES_CONFIG = ROOT / 'configs' / 'asset_sources.json'
DEFAULT_RAW_DIR = ROOT / 'assets' / 'raw'
DEFAULT_EXTRACTED_DIR = ROOT / 'assets' / 'normalized'
DEFAULT_PURCHASED_DIR = ROOT / 'assets' / 'purchased'
USER_AGENT = 'SoundBookWorker-M7-AssetFetch/1.0 (+https://github.com/SoundBookWorker)'
# Same identifiable browser UA the working CC0 fetcher uses for Kenney and itch.io.
BROWSER_USER_AGENT = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) SoundBookWorker-cc0-fetch/1.0'
_KENNEY_ASSET_URL_RE = re.compile(
    r'https?://(?:www\.)?kenney\.nl/assets/([A-Za-z0-9][A-Za-z0-9._-]*)',
    re.IGNORECASE,
)
_ITCH_PAGE_RE = re.compile(r'https://[^/?#]+\.itch\.io/[^/?#]+', re.IGNORECASE)

# Safe extraction default limits
DEFAULT_MAX_TOTAL_BYTES = 2 * 1024 * 1024 * 1024  # 2 GiB
DEFAULT_MAX_FILE_BYTES = 512 * 1024 * 1024        # 512 MiB
DEFAULT_MAX_FILES = 10_000
DEFAULT_MAX_COMPRESSION_RATIO = 100.0
DEFAULT_RATIO_MIN_UNCOMPRESSED = 16 * 1024        # 16 KiB floor before ratio check applies

UNTRUSTED_SCRIPT_SUFFIXES = frozenset({'.py', '.pyc', '.pyo', '.pyw'})
SUSPICIOUS_EXEC_SUFFIXES = frozenset({'.exe', '.dll', '.bat', '.cmd', '.ps1', '.vbs', '.scr'})


class ZipSecurityError(ValueError):
    """Raised when a zip archive violates security checks (Zip Slip, symlink escape, etc.)."""


class ZipSlipError(ZipSecurityError):
    """Raised when a zip member attempts path traversal or absolute extraction."""


class ZipBombError(ZipSecurityError):
    """Raised when a zip archive exceeds uncompressed size, file count, or compression ratio caps."""


class ManualDownloadRequired(RuntimeError):
    """Raised when a source requires manual browser login, captcha, or purchase (never bypassed)."""

    def __init__(self, pack_id: str, source_url: str, reason: str, purchased_dir: Path = DEFAULT_PURCHASED_DIR):
        self.pack_id = pack_id
        self.source_url = source_url
        self.reason = reason
        self.drop_dir = Path(purchased_dir) / pack_id
        message = (
            f'Manual download required for "{pack_id}" ({reason}).\n'
            f'  1. Download legitimately from: {source_url or "<vendor portal>"}\n'
            f'  2. Place the downloaded .zip or extracted folder into: {self.drop_dir}\n'
            f'  3. Run: python tools/m7/fetch_assets.py --import-purchased {pack_id}'
        )
        super().__init__(message)


# Built-in fallback catalog matching M7.1 open asset sources
DEFAULT_ASSET_SOURCES: dict[str, Any] = {
    'schema_version': 1,
    'sources': [
        {
            'id': 'kenney_space_kit',
            'title': 'Kenney Space Kit (2.0)',
            'author': 'Kenney (www.kenney.nl)',
            'provider': 'kenney',
            'category': 'environment',
            'genre': 'sci-fi',
            'art_style': 'stylized_lowpoly',
            'claimed_license': 'CC0-1.0',
            'source_url': 'https://kenney.nl/assets/space-kit',
            'kenney_download_id': '6173736574732f73706163652d6b6974',
            'archive_name': 'kenney_space-kit.zip',
            'access_mode': 'direct',
            'semantic_tags': ['space', 'lunar', 'corridor', 'rover', 'scifi', 'modular'],
        },
        {
            'id': 'kenney_space_station_kit',
            'title': 'Kenney Space Station Kit',
            'author': 'Kenney (www.kenney.nl)',
            'provider': 'kenney',
            'category': 'environment',
            'genre': 'sci-fi',
            'art_style': 'stylized_lowpoly',
            'claimed_license': 'CC0-1.0',
            'source_url': 'https://kenney.nl/assets/space-station-kit',
            'archive_name': 'kenney_space-station-kit.zip',
            'access_mode': 'direct',
            'semantic_tags': ['space_station', 'interior', 'modular', 'corridor', 'scifi'],
        },
        {
            'id': 'kenney_factory_kit',
            'title': 'Kenney Factory / Conveyor Kit',
            'author': 'Kenney (www.kenney.nl)',
            'provider': 'kenney',
            'category': 'environment',
            'genre': 'industrial',
            'art_style': 'stylized_lowpoly',
            'claimed_license': 'CC0-1.0',
            'source_url': 'https://kenney.nl/assets/conveyor-kit',
            'archive_name': 'kenney_factory-kit.zip',
            'access_mode': 'direct',
            'semantic_tags': ['factory', 'industrial', 'machinery', 'conveyor', 'prop'],
        },
        {
            'id': 'kenney_scifi_sounds',
            'title': 'Kenney Sci-Fi Sounds',
            'author': 'Kenney (www.kenney.nl)',
            'provider': 'kenney',
            'category': 'audio',
            'genre': 'sci-fi',
            'art_style': 'sfx',
            'claimed_license': 'CC0-1.0',
            'source_url': 'https://kenney.nl/assets/sci-fi-sounds',
            'archive_name': 'kenney_sci-fi-sounds.zip',
            'access_mode': 'direct',
            'semantic_tags': ['sfx', 'scifi', 'laser', 'console', 'door', 'ambience'],
        },
        {
            'id': 'quaternius_universal_base_characters',
            'title': 'Quaternius Universal Base Characters [Standard]',
            'author': 'Quaternius',
            'provider': 'quaternius',
            'category': 'character',
            'genre': 'universal',
            'art_style': 'stylized_humanoid',
            'claimed_license': 'QAL-1.0',
            'source_url': 'https://quaternius.com/packs/universalbasecharacters.html',
            'itch_page': 'https://quaternius.itch.io/universal-base-characters',
            'itch_upload_name': 'Universal Base Characters[Standard].zip',
            'archive_name': 'Universal_Base_Characters_Standard.zip',
            'access_mode': 'itch_free',
            'notes': 'Verify archived License.txt (pre-Aug-28-2026 archives may be CC0-1.0; newer downloads are QAL-1.0).',
            'semantic_tags': ['character', 'humanoid', 'rigged', 'base_mesh'],
        },
        {
            'id': 'quaternius_universal_animation_library',
            'title': 'Quaternius Universal Animation Library [Standard]',
            'author': 'Quaternius',
            'provider': 'quaternius',
            'category': 'animation',
            'genre': 'universal',
            'art_style': 'stylized_humanoid',
            'claimed_license': 'QAL-1.0',
            'source_url': 'https://quaternius.com/packs/universalanimationlibrary.html',
            'itch_page': 'https://quaternius.itch.io/universal-animation-library',
            'itch_upload_name': 'Universal Animation Library[Standard].zip',
            'archive_name': 'Universal_Animation_Library_Standard.zip',
            'access_mode': 'itch_free',
            'semantic_tags': ['animation', 'humanoid', 'locomotion', 'idle'],
        },
        {
            'id': 'quaternius_universal_animation_library_2',
            'title': 'Quaternius Universal Animation Library 2 [Standard]',
            'author': 'Quaternius',
            'provider': 'quaternius',
            'category': 'animation',
            'genre': 'universal',
            'art_style': 'stylized_humanoid',
            'claimed_license': 'QAL-1.0',
            'source_url': 'https://quaternius.com/packs/universalanimationlibrary2.html',
            'itch_page': 'https://quaternius.itch.io/universal-animation-library-2',
            'itch_upload_name': 'Universal Animation Library 2[Standard].zip',
            'archive_name': 'Universal_Animation_Library_2_Standard.zip',
            'access_mode': 'itch_free',
            'semantic_tags': ['animation', 'humanoid', 'gestures', 'action'],
        },
        {
            'id': 'quaternius_modular_scifi_megakit',
            'title': 'Quaternius Modular Sci-Fi MegaKit',
            'author': 'Quaternius',
            'provider': 'quaternius',
            'category': 'environment',
            'genre': 'sci-fi',
            'art_style': 'stylized_lowpoly',
            'claimed_license': 'QAL-1.0',
            'source_url': 'https://quaternius.com/packs/modularscifimegakit.html',
            'archive_name': 'Quaternius_Modular_SciFi_MegaKit.zip',
            'access_mode': 'manual',
            'semantic_tags': ['scifi', 'modular', 'base', 'corridor', 'interior'],
        },
        {
            'id': 'quaternius_scifi_essentials',
            'title': 'Quaternius Sci-Fi Essentials Kit',
            'author': 'Quaternius',
            'provider': 'quaternius',
            'category': 'prop',
            'genre': 'sci-fi',
            'art_style': 'stylized_lowpoly',
            'claimed_license': 'QAL-1.0',
            'source_url': 'https://quaternius.com/packs/scifiessentials.html',
            'archive_name': 'Quaternius_SciFi_Essentials.zip',
            'access_mode': 'manual',
            'semantic_tags': ['scifi', 'props', 'crates', 'consoles', 'equipment'],
        },
        {
            'id': 'quaternius_ultimate_modular_ruins',
            'title': 'Quaternius Ultimate Modular Ruins',
            'author': 'Quaternius',
            'provider': 'quaternius',
            'category': 'environment',
            'genre': 'fantasy_adventure',
            'art_style': 'stylized_lowpoly',
            'claimed_license': 'QAL-1.0',
            'source_url': 'https://quaternius.com/packs/ultimatemodularruins.html',
            'archive_name': 'Quaternius_Ultimate_Modular_Ruins.zip',
            'access_mode': 'manual',
            'semantic_tags': ['ruins', 'ancient', 'modular', 'environment', 'stone'],
        },
        {
            'id': 'polyhaven_api',
            'title': 'Poly Haven Open API (HDRIs, Textures, 3D Models)',
            'author': 'Poly Haven Contributors',
            'provider': 'polyhaven',
            'category': 'environment',
            'genre': 'universal',
            'art_style': 'pbr_realistic',
            'claimed_license': 'CC0-1.0',
            'source_url': 'https://polyhaven.com/',
            'api_base': 'https://api.polyhaven.com',
            'access_mode': 'api',
            'semantic_tags': ['hdri', 'pbr', 'textures', 'models', 'cc0'],
        },
        {
            'id': 'ambientcg_api',
            'title': 'ambientCG Open API (PBR Materials)',
            'author': 'ambientCG (Lennart Demes)',
            'provider': 'ambientcg',
            'category': 'material',
            'genre': 'universal',
            'art_style': 'pbr_realistic',
            'claimed_license': 'CC0-1.0',
            'source_url': 'https://ambientcg.com/',
            'api_base': 'https://ambientcg.com/api/v2/full_json',
            'access_mode': 'api',
            'semantic_tags': ['pbr', 'materials', 'textures', 'cc0'],
        },
        {
            'id': 'freesound_api',
            'title': 'Freesound API (CC0 / CC-BY Audio Only)',
            'author': 'Freesound Contributors',
            'provider': 'freesound',
            'category': 'audio',
            'genre': 'universal',
            'art_style': 'sfx',
            'claimed_license': 'CC-BY-4.0',
            'allowed_licenses': ['CC0-1.0', 'CC-BY-4.0', 'CC-BY-3.0'],
            'source_url': 'https://freesound.org/',
            'api_base': 'https://freesound.org/apiv2',
            'api_key_env': 'FREESOUND_API_KEY',
            'access_mode': 'api',
            'semantic_tags': ['audio', 'sfx', 'foley', 'ambience'],
        },
        {
            'id': 'blender_human_base_meshes',
            'title': 'Blender Studio Human Base Meshes Bundle',
            'author': 'Blender Foundation',
            'provider': 'blender',
            'category': 'character',
            'genre': 'universal',
            'art_style': 'realistic_sculpt',
            'claimed_license': 'CC0-1.0',
            'source_url': 'https://www.blender.org/download/demo-files/',
            'archive_name': 'human_base_meshes_bundle.zip',
            'access_mode': 'manual',
            'semantic_tags': ['character', 'anatomy', 'human', 'base_mesh', 'cc0'],
        },
    ],
}


def _normalize_source_entry(entry: dict[str, Any]) -> dict[str, Any]:
    """Normalize config schema aliases (name/title, declared_license/claimed_license, download_flow/access_mode)."""
    item = dict(entry)
    if not item.get('title') and item.get('name'):
        item['title'] = item['name']
    if not item.get('claimed_license') and item.get('declared_license'):
        item['claimed_license'] = item['declared_license']
    if not item.get('access_mode') and item.get('download_flow'):
        flow = str(item['download_flow']).lower()
        if flow == 'manual_import':
            item['access_mode'] = 'manual'
        elif flow.endswith('_api'):
            item['access_mode'] = 'api'
        else:
            item['access_mode'] = flow
    return item


def load_asset_sources(config_path: str | Path | None = None) -> list[dict[str, Any]]:
    """Load asset catalog from ``configs/asset_sources.json`` or fall back to built-in M7.1 catalog."""
    path = Path(config_path) if config_path is not None else DEFAULT_SOURCES_CONFIG
    if path.is_file():
        data = json.loads(path.read_text(encoding='utf-8'))
        if isinstance(data, dict):
            sources = data.get('sources') or data.get('packs') or data.get('assets')
            if isinstance(sources, list):
                return [_normalize_source_entry(s) for s in sources if isinstance(s, dict)]
        elif isinstance(data, list):
            return [_normalize_source_entry(s) for s in data if isinstance(s, dict)]
    return [_normalize_source_entry(s) for s in DEFAULT_ASSET_SOURCES['sources']]


def _check_zip_member_path(member_name: str, target_dir: Path) -> Path:
    """Validate a zip member path against Zip Slip (absolute paths, traversal, null bytes, escape)."""
    if '\x00' in member_name:
        raise ZipSlipError(f'Zip member contains null byte: {member_name!r}')

    normalized = member_name.replace('\\', '/')
    # Block Windows drive letters (e.g. C:/..., C:foo) and UNC / leading slashes
    if normalized.startswith('/') or normalized.startswith('//') or re.match(r'^[A-Za-z]:', normalized):
        raise ZipSlipError(f'Zip Slip blocked (absolute path): {member_name!r}')

    parts = [p for p in normalized.split('/') if p not in ('', '.')]
    if any(p == '..' for p in parts):
        raise ZipSlipError(f'Zip Slip blocked (path traversal): {member_name!r}')

    clean_rel = posixpath.normpath(normalized)
    if clean_rel.startswith('..') or clean_rel.startswith('/'):
        raise ZipSlipError(f'Zip Slip blocked (normalized escape): {member_name!r}')

    resolved_root = target_dir.resolve()
    dest = (resolved_root / Path(*parts)).resolve()
    try:
        dest.relative_to(resolved_root)
    except ValueError as exc:
        raise ZipSlipError(f'Zip Slip blocked (outside target directory): {member_name!r}') from exc
    return dest


def _is_zip_symlink(info: zipfile.ZipInfo) -> bool:
    mode = (info.external_attr >> 16) & 0o170000
    return mode == 0o120000


def safe_extract_zip(
    archive_path: str | Path,
    target_dir: str | Path,
    *,
    max_total_bytes: int = DEFAULT_MAX_TOTAL_BYTES,
    max_file_bytes: int = DEFAULT_MAX_FILE_BYTES,
    max_files: int = DEFAULT_MAX_FILES,
    max_compression_ratio: float = DEFAULT_MAX_COMPRESSION_RATIO,
    ratio_min_uncompressed: int = DEFAULT_RATIO_MIN_UNCOMPRESSED,
    quarantine_dir: Path | None = DEFAULT_QUARANTINE_DIR,
    pack_id: str | None = None,
    root_dir: Path = ROOT,
    include_patterns: list[str] | None = None,
) -> dict[str, Any]:
    """Safely extract a zip archive with Zip-Slip, Zip-Bomb, and untrusted ``.py`` blocking.

    - Rejects any member with ``..``, absolute paths, drive letters, null bytes, or symlinks.
    - Rejects archives whose declared OR actual streamed uncompressed size/ratio exceeds limits.
    - Refuses to extract or execute ``.py`` / ``.pyc`` / ``.pyo`` / ``.pyw`` scripts from
      third-party packs (skips them with a warning and records them in ``blocked_scripts``).
    """
    archive = Path(archive_path)
    target = Path(target_dir)
    if not archive.is_file():
        raise FileNotFoundError(f'Archive not found: {archive}')

    compiled_patterns = [re.compile(p) for p in include_patterns] if include_patterns else None
    extracted_files: list[dict[str, Any]] = []
    blocked_scripts: list[dict[str, Any]] = []
    total_written = 0
    file_count = 0

    with zipfile.ZipFile(archive, 'r') as zf:
        infos = zf.infolist()

        # Pass 1: Pre-validate all members (Zip Slip, symlinks, header bomb checks) BEFORE writing anything!
        declared_total = 0
        for info in infos:
            name = info.filename
            if '__MACOSX' in name.split('/'):
                continue
            if _is_zip_symlink(info):
                raise ZipSlipError(f'Zip symlink blocked: {name!r}')
            # Validate even directory entries against path traversal
            _check_zip_member_path(name, target)
            if info.is_dir():
                continue

            file_count += 1
            if file_count > max_files:
                raise ZipBombError(f'Zip bomb blocked: member count exceeds limit {max_files}')
            if info.file_size > max_file_bytes:
                raise ZipBombError(
                    f'Zip bomb blocked: member {name!r} declared size {info.file_size} > {max_file_bytes}'
                )
            declared_total += info.file_size
            if declared_total > max_total_bytes:
                raise ZipBombError(
                    f'Zip bomb blocked: declared total uncompressed size {declared_total} > {max_total_bytes}'
                )
            if info.file_size >= ratio_min_uncompressed and info.compress_size > 0:
                ratio = info.file_size / float(info.compress_size)
                if ratio > max_compression_ratio:
                    raise ZipBombError(
                        f'Zip bomb blocked: member {name!r} compression ratio {ratio:.1f}x > {max_compression_ratio:.1f}x'
                    )

        # Pass 2: Stream-extract with real-time byte counting (defeats spoofed zip headers)
        target.mkdir(parents=True, exist_ok=True)
        for info in infos:
            name = info.filename
            if info.is_dir() or '__MACOSX' in name.split('/'):
                continue
            if compiled_patterns and not any(p.search(name) for p in compiled_patterns):
                continue

            dest = _check_zip_member_path(name, target)
            suffix = dest.suffix.lower()

            # Block untrusted Python scripts (and warn on executables) from third-party packs
            if suffix in UNTRUSTED_SCRIPT_SUFFIXES or suffix in SUSPICIOUS_EXEC_SUFFIXES:
                reason = f'Blocked untrusted script/executable inside third-party pack: {name}'
                warnings.warn(reason, RuntimeWarning, stacklevel=2)
                blocked_entry = {
                    'archive_member': name,
                    'suffix': suffix,
                    'reason': reason,
                    'executed': False,
                    'extracted': False,
                }
                blocked_scripts.append(blocked_entry)
                if quarantine_dir is not None:
                    quarantine_asset(
                        pack_id=pack_id or archive.stem,
                        asset_path=f'{archive.name}::{name}',
                        reason=reason,
                        license_id='UNTRUSTED_SCRIPT',
                        quarantine_dir=quarantine_dir,
                        root_dir=root_dir,
                        copy_file=False,
                    )
                continue

            dest.parent.mkdir(parents=True, exist_ok=True)
            hasher = hashlib.sha256()
            member_written = 0
            try:
                with zf.open(info, 'r') as src_stream, dest.open('wb') as out_stream:
                    while True:
                        chunk = src_stream.read(65536)
                        if not chunk:
                            break
                        member_written += len(chunk)
                        total_written += len(chunk)
                        if member_written > max_file_bytes:
                            raise ZipBombError(
                                f'Zip bomb blocked: streamed member {name!r} exceeded {max_file_bytes} bytes'
                            )
                        if total_written > max_total_bytes:
                            raise ZipBombError(
                                f'Zip bomb blocked: streamed total exceeded {max_total_bytes} bytes'
                            )
                        if member_written >= ratio_min_uncompressed and info.compress_size > 0:
                            ratio = member_written / float(info.compress_size)
                            if ratio > max_compression_ratio:
                                raise ZipBombError(
                                    f'Zip bomb blocked: streamed ratio for {name!r} ({ratio:.1f}x) > {max_compression_ratio:.1f}x'
                                )
                        hasher.update(chunk)
                        out_stream.write(chunk)
            except ZipBombError:
                if dest.exists():
                    dest.unlink(missing_ok=True)
                raise

            extracted_files.append({
                'path': dest.resolve().as_posix(),
                'archive_member': name,
                'bytes': member_written,
                'sha256': hasher.hexdigest(),
            })

    return {
        'archive': archive.resolve().as_posix(),
        'archive_sha256': sha256_file(archive),
        'target_dir': target.resolve().as_posix(),
        'extracted_files': extracted_files,
        'blocked_scripts': blocked_scripts,
        'total_bytes': total_written,
    }


def _looks_like_captcha_or_login(status_code: int, content_type: str, sample_bytes: bytes) -> str | None:
    if status_code in (401, 403):
        return f'HTTP {status_code} (login/paywall/access restriction)'
    if 'text/html' in (content_type or '').lower():
        text = sample_bytes.decode('utf-8', errors='ignore').lower()
        markers = (
            'cf-browser-verification',
            'attention required! | cloudflare',
            'g-recaptcha',
            'hcaptcha',
            'turnstile',
            'please verify you are human',
            'sign in to download',
            'log in to download',
            'purchase to download',
        )
        for marker in markers:
            if marker in text:
                return f'Detected interactive gate ({marker})'
    return None


def download_with_resume(
    url: str,
    dest_path: str | Path,
    *,
    expected_sha256: str | None = None,
    pack_id: str = 'pack',
    source_url: str = '',
    max_retries: int = 5,
    base_backoff_s: float = 2.0,
    timeout_s: float = 120.0,
    headers: dict[str, str] | None = None,
    session: Any = None,
    purchased_dir: Path = DEFAULT_PURCHASED_DIR,
) -> dict[str, Any]:
    """Download ``url`` to ``dest_path`` with SHA256 cache hit, HTTP Range resume, and exponential backoff.

    Never re-downloads a cached file whose SHA256 already matches ``expected_sha256`` (or its
    accompanying ``.sha256`` cache receipt when ``expected_sha256`` is not specified).
    Raises :class:`ManualDownloadRequired` on login/paywall/captcha responses instead of bypassing.
    """
    dest = Path(dest_path)
    dest.parent.mkdir(parents=True, exist_ok=True)
    receipt = dest.with_suffix(dest.suffix + '.sha256')

    # Cache check: never re-download valid cached file
    if dest.is_file():
        actual_sha = sha256_file(dest)
        if expected_sha256:
            if actual_sha.lower() == expected_sha256.lower():
                return {
                    'path': dest.resolve().as_posix(),
                    'sha256': actual_sha,
                    'bytes': dest.stat().st_size,
                    'cached': True,
                    'resumed': False,
                }
        elif receipt.is_file() and receipt.read_text(encoding='utf-8').strip().lower() == actual_sha.lower():
            return {
                'path': dest.resolve().as_posix(),
                'sha256': actual_sha,
                'bytes': dest.stat().st_size,
                'cached': True,
                'resumed': False,
            }

    if session is None:
        import requests
        session = requests.Session()
        session.headers['User-Agent'] = USER_AGENT

    partial = dest.with_suffix(dest.suffix + '.part')
    resumed = False
    last_error: BaseException | None = None

    for attempt in range(max_retries):
        req_headers = dict(headers or {})
        existing_size = partial.stat().st_size if partial.is_file() else 0
        if existing_size > 0:
            req_headers['Range'] = f'bytes={existing_size}-'

        try:
            with session.get(url, headers=req_headers, stream=True, timeout=timeout_s) as resp:
                status = int(resp.status_code)
                ctype = str(resp.headers.get('Content-Type') or '')

                if status in (401, 403):
                    raise ManualDownloadRequired(
                        pack_id, source_url or url, f'HTTP {status} access restriction', purchased_dir=purchased_dir
                    )
                if status == 416 and existing_size > 0:
                    # Server says range already satisfied — restart cleanly
                    partial.unlink(missing_ok=True)
                    continue
                if status in (429, 500, 502, 503, 504):
                    delay = base_backoff_s * (2 ** attempt)
                    time.sleep(delay)
                    last_error = RuntimeError(f'HTTP {status} from {url}')
                    continue

                resp.raise_for_status()

                append_mode = (status == 206 and existing_size > 0)
                if append_mode:
                    resumed = True
                mode = 'ab' if append_mode else 'wb'

                iterator = resp.iter_content(chunk_size=1 << 20)
                first_chunk = next(iterator, b'')
                gate = _looks_like_captcha_or_login(status, ctype, first_chunk[:4096])
                if gate:
                    raise ManualDownloadRequired(pack_id, source_url or url, gate, purchased_dir=purchased_dir)

                with partial.open(mode) as handle:
                    if first_chunk:
                        handle.write(first_chunk)
                    for chunk in iterator:
                        if chunk:
                            handle.write(chunk)

                partial.replace(dest)
                actual_sha = sha256_file(dest)
                if expected_sha256 and actual_sha.lower() != expected_sha256.lower():
                    dest.unlink(missing_ok=True)
                    raise ValueError(
                        f'SHA256 mismatch for {pack_id}: expected {expected_sha256}, got {actual_sha}'
                    )
                receipt.write_text(actual_sha + '\n', encoding='utf-8')
                return {
                    'path': dest.resolve().as_posix(),
                    'sha256': actual_sha,
                    'bytes': dest.stat().st_size,
                    'cached': False,
                    'resumed': resumed,
                }
        except ManualDownloadRequired:
            raise
        except Exception as exc:
            last_error = exc
            if attempt + 1 < max_retries:
                time.sleep(base_backoff_s * (2 ** attempt))

    raise RuntimeError(f'Failed to download {pack_id} from {url} after {max_retries} attempts: {last_error}')


def kenney_download_id_from_source_url(source_url: str) -> str | None:
    """Hex id Kenney's Download button sends to ``/download-link/<hex>``.

    ``https://kenney.nl/assets/space-station-kit`` -> ``assets/space-station-kit``
    -> lowercase hex. This matches the working ``kenney_space_kit`` id
    ``6173736574732f73706163652d6b6974`` (``assets/space-kit``).
    """
    match = _KENNEY_ASSET_URL_RE.search(source_url or '')
    if not match:
        return None
    return ('assets/' + match.group(1)).encode('utf-8').hex()


def _resolver_request(
    session: Any,
    method: str,
    url: str,
    *,
    pack_id: str,
    source_url: str,
    purchased_dir: Path,
    max_attempts: int = 6,
    **kwargs: Any,
) -> Any:
    """GET/POST a small public resolver response.

    Retries HTTP 429 and transient 5xx. HTTP 401/403 become manual-download
    instructions. This does not solve captchas or replay a paid checkout.
    """
    last_error: BaseException | None = None
    timeout = kwargs.pop('timeout', 120)
    for attempt in range(max_attempts):
        response = session.request(method, url, timeout=timeout, **kwargs)
        status = int(response.status_code)
        if status in (401, 403):
            raise ManualDownloadRequired(
                pack_id,
                source_url or url,
                f'HTTP {status} (login/paywall/access restriction)',
                purchased_dir=purchased_dir,
            )
        if status == 429 or status in (500, 502, 503, 504):
            last_error = RuntimeError(f'HTTP {status} from {url}')
            time.sleep(15 * (attempt + 1))
            continue
        try:
            response.raise_for_status()
        except Exception as exc:
            raise RuntimeError(f'{pack_id}: resolver HTTP {status} for {url}: {exc}') from exc
        return response
    raise RuntimeError(f'{pack_id}: resolver gave up on {url}: {last_error}')


def _public_http_url(url: str, *, pack_id: str, source_url: str, purchased_dir: Path) -> str:
    cleaned = str(url or '').strip()
    if not cleaned.startswith(('https://', 'http://')):
        raise ManualDownloadRequired(
            pack_id,
            source_url,
            'Resolver did not return a public http(s) file URL',
            purchased_dir=purchased_dir,
        )
    return cleaned


def _html_gate(response: Any) -> str | None:
    return _looks_like_captcha_or_login(
        int(response.status_code),
        str(response.headers.get('Content-Type') or ''),
        response.content[:8192],
    )


def _resolve_kenney_url(
    session: Any,
    pack: dict[str, Any],
    *,
    purchased_dir: Path = DEFAULT_PURCHASED_DIR,
) -> str:
    """Resolve a Kenney pack through the public ``/download-link/<hex>`` endpoint."""
    pack_id = str(pack.get('id') or 'kenney')
    page = str(pack.get('source_url') or pack.get('source_page') or 'https://kenney.nl/assets')
    download_id = kenney_download_id_from_source_url(page) or str(pack.get('kenney_download_id') or '').strip()
    session.headers['User-Agent'] = BROWSER_USER_AGENT
    # Visiting the asset page is what the Download button does before the signed link.
    page_resp = _resolver_request(
        session, 'GET', page,
        pack_id=pack_id, source_url=page, purchased_dir=purchased_dir,
    )
    if not download_id:
        match = re.search(r'/download-link/([0-9a-fA-F]+)', page_resp.text or '')
        if not match:
            gate = _html_gate(page_resp)
            raise ManualDownloadRequired(
                pack_id,
                page,
                gate or 'Could not derive Kenney download id from assets/<slug> or the public asset page',
                purchased_dir=purchased_dir,
            )
        download_id = match.group(1)
    link_resp = _resolver_request(
        session,
        'GET',
        'https://kenney.nl/download-link/' + download_id,
        pack_id=pack_id,
        source_url=page,
        purchased_dir=purchased_dir,
        headers={'Referer': page},
    )
    try:
        payload = link_resp.json()
    except ValueError as exc:
        gate = _html_gate(link_resp)
        raise ManualDownloadRequired(
            pack_id,
            page,
            gate or 'Kenney download-link did not return JSON (site change or interactive gate)',
            purchased_dir=purchased_dir,
        ) from exc
    if not isinstance(payload, dict) or not payload.get('url'):
        raise ManualDownloadRequired(pack_id, page, 'Kenney API returned no download URL', purchased_dir=purchased_dir)
    return _public_http_url(str(payload['url']), pack_id=pack_id, source_url=page, purchased_dir=purchased_dir)


def _resolve_itch_free_url(
    session: Any,
    pack: dict[str, Any],
    *,
    purchased_dir: Path = DEFAULT_PURCHASED_DIR,
) -> str:
    """Resolve an itch.io free pack the same way the public Download button does.

    Posts the page CSRF token to ``/download_url``, then to ``/file/<upload>``.
    A missing form, a purchase error, or a captcha/login page stops with manual
    instructions. Paid catalog entries never reach this function.
    """
    pack_id = str(pack.get('id') or 'itch')
    page = str(pack.get('itch_page') or '').strip()
    if not page and 'itch.io/' in str(pack.get('source_url') or ''):
        page = str(pack.get('source_url') or '').strip()
    source_url = page or str(pack.get('source_url') or '')
    if not _ITCH_PAGE_RE.search(page):
        raise ManualDownloadRequired(
            pack_id,
            source_url,
            'No public itch.io free download page is configured',
            purchased_dir=purchased_dir,
        )
    page = page.split('?', 1)[0].rstrip('/')
    session.headers['User-Agent'] = BROWSER_USER_AGENT
    html_resp = _resolver_request(
        session, 'GET', page,
        pack_id=pack_id, source_url=page, purchased_dir=purchased_dir,
    )
    html = html_resp.text or ''
    csrf = re.search(r'name="csrf_token" value="([^"]+)"', html)
    if not csrf:
        gate = _html_gate(html_resp)
        raise ManualDownloadRequired(
            pack_id,
            page,
            gate or 'itch.io page has no public csrf download form (login, password, or paywall)',
            purchased_dir=purchased_dir,
        )
    time.sleep(2)
    meta_resp = _resolver_request(
        session, 'POST', page + '/download_url',
        pack_id=pack_id, source_url=page, purchased_dir=purchased_dir,
        data={'csrf_token': csrf.group(1)},
    )
    try:
        meta = meta_resp.json()
    except ValueError as exc:
        gate = _html_gate(meta_resp)
        raise ManualDownloadRequired(
            pack_id,
            page,
            gate or 'itch.io download_url did not return JSON',
            purchased_dir=purchased_dir,
        ) from exc
    if not isinstance(meta, dict) or meta.get('errors') or not meta.get('url'):
        raise ManualDownloadRequired(
            pack_id,
            page,
            'itch.io did not grant a free download_url (purchase, login, or captcha required)',
            purchased_dir=purchased_dir,
        )
    download_page_url = _public_http_url(
        str(meta['url']), pack_id=pack_id, source_url=page, purchased_dir=purchased_dir,
    )
    time.sleep(2)
    download_resp = _resolver_request(
        session, 'GET', download_page_url,
        pack_id=pack_id, source_url=page, purchased_dir=purchased_dir,
    )
    download_html = download_resp.text or ''
    csrf2 = re.search(r'name="csrf_token" value="([^"]+)"', download_html)
    upload_name = str(pack.get('itch_upload_name') or '').strip()
    upload_id = None
    for match in re.finditer(
        r'data-upload_id="(\d+)"[\s\S]{0,1200}?class="upload_name"[\s\S]{0,200}?title="([^"]+)"',
        download_html,
    ):
        if upload_name and match.group(2).strip() == upload_name:
            upload_id = match.group(1)
            break
    if upload_id is None:
        ids = re.findall(r'data-upload_id="(\d+)"', download_html)
        names = re.findall(r'class="name" title="([^"]+)"', download_html)
        pairs = dict(zip(names, ids))
        upload_id = pairs.get(upload_name) if upload_name else None
        if upload_id is None and len(ids) == 1:
            upload_id = ids[0]
    if upload_id is None:
        gate = _html_gate(download_resp)
        raise ManualDownloadRequired(
            pack_id,
            page,
            gate or f'Could not find free upload {upload_name or "(single file)"} on the public download page',
            purchased_dir=purchased_dir,
        )
    time.sleep(2)
    # The download page authorises the session cookie; the button posts without a key.
    file_resp = _resolver_request(
        session,
        'POST',
        f'{page}/file/{upload_id}',
        pack_id=pack_id,
        source_url=page,
        purchased_dir=purchased_dir,
        params={'source': 'game_download'},
        data={'csrf_token': csrf2.group(1) if csrf2 else csrf.group(1)},
    )
    try:
        file_json = file_resp.json()
    except ValueError as exc:
        gate = _html_gate(file_resp)
        raise ManualDownloadRequired(
            pack_id,
            page,
            gate or 'itch.io file endpoint did not return JSON',
            purchased_dir=purchased_dir,
        ) from exc
    if not isinstance(file_json, dict) or file_json.get('errors') or not file_json.get('url'):
        raise ManualDownloadRequired(
            pack_id,
            page,
            'itch.io returned no free file URL (purchase or login still required)',
            purchased_dir=purchased_dir,
        )
    return _public_http_url(
        str(file_json['url']), pack_id=pack_id, source_url=page, purchased_dir=purchased_dir,
    )


def _resolve_polyhaven_file_url(session: Any, asset_id: str, *, asset_type: str = 'models', resolution: str = '2k') -> str:
    resp = session.get(f'https://api.polyhaven.com/files/{asset_id}', timeout=60)
    resp.raise_for_status()
    data = resp.json()
    for fmt in ('gltf', 'hdr', 'exr', 'Diffuse'):
        node = data.get(fmt)
        if isinstance(node, dict):
            res_node = node.get(resolution) or next(iter(node.values()), None)
            if isinstance(res_node, dict):
                sub = res_node.get('gltf') or res_node.get('hdr') or res_node.get('png') or res_node
                if isinstance(sub, dict) and sub.get('url'):
                    return str(sub['url'])
    raise RuntimeError(f'Poly Haven API did not return a downloadable file URL for {asset_id}')


def _resolve_ambientcg_url(session: Any, asset_id: str, *, resolution: str = '2K-PNG') -> str:
    resp = session.get(
        'https://ambientcg.com/api/v2/full_json',
        params={'id': asset_id, 'include': 'downloadData'},
        timeout=60,
    )
    resp.raise_for_status()
    data = resp.json()
    found = data.get('foundAssets') or []
    if not found:
        raise RuntimeError(f'ambientCG asset not found: {asset_id}')
    dl = (found[0].get('downloadFolders') or {}).get('default', {}).get('downloadFiletypeCategories', {})
    zip_files = (dl.get('zip') or {}).get('downloads') or []
    for item in zip_files:
        if item.get('attribute') == resolution and item.get('fullDownloadPath'):
            return str(item['fullDownloadPath'])
    if zip_files and zip_files[0].get('fullDownloadPath'):
        return str(zip_files[0]['fullDownloadPath'])
    raise RuntimeError(f'No zip download found on ambientCG for {asset_id}')


def _query_freesound_open(session: Any, query: str, *, limit: int = 5) -> list[dict[str, Any]]:
    api_key = os.environ.get('FREESOUND_API_KEY')
    if not api_key:
        raise ManualDownloadRequired(
            'freesound_api',
            'https://freesound.org/apiv2/apply/',
            'FREESOUND_API_KEY environment variable is not set',
        )
    resp = session.get(
        'https://freesound.org/apiv2/search/text/',
        params={
            'query': query,
            'filter': 'license:("Creative Commons 0" OR "Attribution")',
            'fields': 'id,name,username,license,url,previews',
            'page_size': limit,
            'token': api_key,
        },
        timeout=60,
    )
    resp.raise_for_status()
    return list(resp.json().get('results') or [])


def import_purchased_pack(
    pack_id_or_path: str | Path,
    *,
    claimed_license: str | None = None,
    author: str = '',
    source_url: str = '',
    purchased_dir: Path = DEFAULT_PURCHASED_DIR,
    extracted_dir: Path = DEFAULT_EXTRACTED_DIR,
    evidence_dir: Path = DEFAULT_EVIDENCE_DIR,
    quarantine_dir: Path = DEFAULT_QUARANTINE_DIR,
    root_dir: Path = ROOT,
) -> dict[str, Any]:
    """Import a user-purchased or manually downloaded pack from ``assets/purchased/<pack_id>/``.

    Safely extracts any ``.zip`` archive(s) found inside, blocks untrusted ``.py`` scripts,
    and runs ``license_audit.audit_pack`` to archive ``License.txt`` evidence.
    """
    candidate = Path(pack_id_or_path)
    if candidate.exists():
        source_path = candidate
        pack_id = candidate.stem if candidate.is_file() else candidate.name
    else:
        pack_id = str(pack_id_or_path)
        source_path = Path(purchased_dir) / pack_id

    if not source_path.exists():
        raise ManualDownloadRequired(
            pack_id,
            source_url or '<vendor download page>',
            f'Purchased pack folder/archive not found at {source_path}',
            purchased_dir=purchased_dir,
        )

    dest_dir = Path(extracted_dir) / pack_id
    dest_dir.mkdir(parents=True, exist_ok=True)
    extraction_reports: list[dict[str, Any]] = []

    if source_path.is_file() and source_path.suffix.lower() == '.zip':
        extraction_reports.append(
            safe_extract_zip(
                source_path,
                dest_dir,
                quarantine_dir=quarantine_dir,
                pack_id=pack_id,
                root_dir=root_dir,
            )
        )
    elif source_path.is_dir():
        zips = sorted(source_path.glob('*.zip'))
        if zips:
            for zpath in zips:
                extraction_reports.append(
                    safe_extract_zip(
                        zpath,
                        dest_dir,
                        quarantine_dir=quarantine_dir,
                        pack_id=pack_id,
                        root_dir=root_dir,
                    )
                )
        else:
            # Copy non-script files from unpacked folder into dest_dir
            blocked_scripts: list[dict[str, Any]] = []
            copied_files: list[dict[str, Any]] = []
            for item in sorted(p for p in source_path.rglob('*') if p.is_file()):
                rel = item.relative_to(source_path)
                if item.suffix.lower() in UNTRUSTED_SCRIPT_SUFFIXES or item.suffix.lower() in SUSPICIOUS_EXEC_SUFFIXES:
                    reason = f'Blocked untrusted script/executable in purchased pack: {rel.as_posix()}'
                    warnings.warn(reason, RuntimeWarning, stacklevel=2)
                    blocked_scripts.append({'member': rel.as_posix(), 'reason': reason, 'extracted': False})
                    quarantine_asset(
                        pack_id=pack_id,
                        asset_path=item,
                        reason=reason,
                        license_id='UNTRUSTED_SCRIPT',
                        quarantine_dir=quarantine_dir,
                        root_dir=root_dir,
                        copy_file=False,
                    )
                    continue
                out_file = dest_dir / rel
                out_file.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(item, out_file)
                copied_files.append({
                    'path': out_file.resolve().as_posix(),
                    'bytes': out_file.stat().st_size,
                    'sha256': sha256_file(out_file),
                })
            extraction_reports.append({
                'target_dir': dest_dir.resolve().as_posix(),
                'extracted_files': copied_files,
                'blocked_scripts': blocked_scripts,
            })

    audit_result = audit_pack(
        dest_dir,
        pack_id=pack_id,
        claimed_license=claimed_license,
        author=author,
        source_url=source_url,
        evidence_dir=evidence_dir,
        quarantine_dir=quarantine_dir,
        root_dir=root_dir,
    )
    return {
        'pack_id': pack_id,
        'imported_utc': utc_now(),
        'source_path': source_path.resolve().as_posix(),
        'dest_dir': dest_dir.resolve().as_posix(),
        'extraction': extraction_reports,
        'license_audit': audit_result,
    }


def fetch_pack(
    pack: dict[str, Any],
    *,
    offline: bool = False,
    raw_dir: Path = DEFAULT_RAW_DIR,
    extracted_dir: Path = DEFAULT_EXTRACTED_DIR,
    purchased_dir: Path = DEFAULT_PURCHASED_DIR,
    evidence_dir: Path = DEFAULT_EVIDENCE_DIR,
    quarantine_dir: Path = DEFAULT_QUARANTINE_DIR,
    root_dir: Path = ROOT,
    query: str | None = None,
) -> dict[str, Any]:
    """Fetch (or use cached archive), safely extract, and run ``license_audit`` on one catalog pack."""
    pack_id = str(pack['id'])
    access_mode = str(pack.get('access_mode') or 'manual')
    archive_name = str(pack.get('archive_name') or f'{pack_id}.zip')
    archive_path = Path(raw_dir) / archive_name

    # If manual/purchased mode and no cached archive exists yet, print instructions without bypassing gates
    if access_mode in ('manual', 'purchased') and not archive_path.is_file():
        purchased_candidate = Path(purchased_dir) / pack_id
        if purchased_candidate.exists():
            return import_purchased_pack(
                purchased_candidate,
                claimed_license=pack.get('claimed_license'),
                author=str(pack.get('author') or ''),
                source_url=str(pack.get('source_url') or ''),
                purchased_dir=purchased_dir,
                extracted_dir=extracted_dir,
                evidence_dir=evidence_dir,
                quarantine_dir=quarantine_dir,
                root_dir=root_dir,
            )
        raise ManualDownloadRequired(
            pack_id,
            str(pack.get('source_url') or ''),
            f'pack access_mode={access_mode}',
            purchased_dir=purchased_dir,
        )

    download_info: dict[str, Any]
    if archive_path.is_file():
        download_info = {
            'path': archive_path.resolve().as_posix(),
            'sha256': sha256_file(archive_path),
            'bytes': archive_path.stat().st_size,
            'cached': True,
            'resumed': False,
        }
    else:
        if offline:
            raise FileNotFoundError(f'Offline mode: cached archive missing for {pack_id} at {archive_path}')
        import requests
        session = requests.Session()
        session.headers['User-Agent'] = USER_AGENT
        provider = str(pack.get('provider') or '')

        if provider == 'kenney' or access_mode == 'kenney':
            url = _resolve_kenney_url(session, pack, purchased_dir=purchased_dir)
        elif provider == 'polyhaven':
            if not query:
                raise ValueError('polyhaven_api requires --query <asset_id>')
            url = _resolve_polyhaven_file_url(session, query)
            archive_path = Path(raw_dir) / f'polyhaven_{query}{Path(url).suffix or ".zip"}'
        elif provider == 'ambientcg':
            if not query:
                raise ValueError('ambientcg_api requires --query <asset_id>')
            url = _resolve_ambientcg_url(session, query)
            archive_path = Path(raw_dir) / f'ambientcg_{query}.zip'
        elif provider == 'freesound':
            if not query:
                raise ValueError('freesound_api requires --query <search_term>')
            results = _query_freesound_open(session, query)
            return {
                'pack_id': pack_id,
                'provider': 'freesound',
                'query': query,
                'results': results,
            }
        elif access_mode == 'itch_free':
            url = _resolve_itch_free_url(session, pack, purchased_dir=purchased_dir)
        elif pack.get('download_url'):
            url = str(pack['download_url'])
        else:
            raise ManualDownloadRequired(
                pack_id,
                str(pack.get('source_url') or ''),
                f'provider "{provider}" requires manual download or explicit download_url',
                purchased_dir=purchased_dir,
            )

        print(f'download {pack_id} -> {archive_path.name}', flush=True)

        download_info = download_with_resume(
            url,
            archive_path,
            expected_sha256=pack.get('expected_sha256'),
            pack_id=pack_id,
            source_url=str(pack.get('source_url') or ''),
            session=session,
            purchased_dir=purchased_dir,
        )

    dest_dir = Path(extracted_dir) / pack_id
    extraction: dict[str, Any]
    if archive_path.suffix.lower() == '.zip':
        extraction = safe_extract_zip(
            archive_path,
            dest_dir,
            quarantine_dir=quarantine_dir,
            pack_id=pack_id,
            root_dir=root_dir,
        )
    else:
        dest_dir.mkdir(parents=True, exist_ok=True)
        copied = dest_dir / archive_path.name
        shutil.copy2(archive_path, copied)
        extraction = {
            'archive': archive_path.resolve().as_posix(),
            'archive_sha256': download_info['sha256'],
            'target_dir': dest_dir.resolve().as_posix(),
            'extracted_files': [{
                'path': copied.resolve().as_posix(),
                'bytes': copied.stat().st_size,
                'sha256': sha256_file(copied),
            }],
            'blocked_scripts': [],
            'total_bytes': copied.stat().st_size,
        }

    # Always run license_audit on every fetched pack to archive License.txt evidence before registering
    audit_result = audit_pack(
        dest_dir,
        pack_id=pack_id,
        claimed_license=pack.get('claimed_license'),
        title=str(pack.get('title') or pack_id),
        author=str(pack.get('author') or ''),
        source_url=str(pack.get('source_url') or ''),
        evidence_dir=evidence_dir,
        quarantine_dir=quarantine_dir,
        root_dir=root_dir,
    )

    return {
        'pack_id': pack_id,
        'downloaded_utc': utc_now(),
        'download': download_info,
        'extraction': extraction,
        'license_audit': audit_result,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description='M7.1 Safe Open Asset Fetcher & Purchased Pack Importer')
    parser.add_argument('--sources', type=Path, default=DEFAULT_SOURCES_CONFIG, help='Path to asset_sources.json')
    parser.add_argument('--list', action='store_true', help='List available packs in catalog')
    parser.add_argument('--pack', action='append', default=[], help='Catalog pack ID to fetch (repeatable)')
    parser.add_argument('--query', default=None, help='Asset ID or search term for API providers (Poly Haven/ambientCG/Freesound)')
    parser.add_argument('--import-purchased', dest='import_purchased', default=None,
                        help='Import a purchased/manual pack from assets/purchased/<pack_id>/ or path')
    parser.add_argument('--claimed-license', default=None, help='Optional claimed license for --import-purchased')
    parser.add_argument('--offline', action='store_true', help='Only use cached archives in assets/raw/')
    parser.add_argument('--raw-dir', type=Path, default=DEFAULT_RAW_DIR)
    parser.add_argument('--extracted-dir', type=Path, default=DEFAULT_EXTRACTED_DIR)
    parser.add_argument('--purchased-dir', type=Path, default=DEFAULT_PURCHASED_DIR)

    args = parser.parse_args(argv)
    catalog = load_asset_sources(args.sources)

    if args.list:
        summary = [
            {
                'id': p.get('id'),
                'title': p.get('title'),
                'provider': p.get('provider'),
                'claimed_license': p.get('claimed_license'),
                'access_mode': p.get('access_mode'),
                'source_url': p.get('source_url'),
            }
            for p in catalog
        ]
        sys.stdout.write(json.dumps({'sources_count': len(summary), 'sources': summary}, ensure_ascii=False, indent=2) + '\n')
        return 0

    if args.import_purchased:
        try:
            res = import_purchased_pack(
                args.import_purchased,
                claimed_license=args.claimed_license,
                purchased_dir=args.purchased_dir,
                extracted_dir=args.extracted_dir,
            )
        except ManualDownloadRequired as exc:
            sys.stderr.write(str(exc) + '\n')
            return 2
        sys.stdout.write(json.dumps(res, ensure_ascii=False, indent=2) + '\n')
        return 0 if res['license_audit']['production_allowed'] else 1

    if not args.pack:
        parser.print_help()
        return 0

    by_id = {str(p['id']): p for p in catalog if isinstance(p, dict) and p.get('id')}
    results = []
    exit_code = 0
    for pack_id in args.pack:
        pack = by_id.get(pack_id)
        if pack is None:
            sys.stderr.write(f'Unknown pack id: {pack_id}\n')
            exit_code = 2
            continue
        try:
            res = fetch_pack(
                pack,
                offline=args.offline,
                raw_dir=args.raw_dir,
                extracted_dir=args.extracted_dir,
                purchased_dir=args.purchased_dir,
                query=args.query,
            )
            results.append(res)
            if isinstance(res.get('license_audit'), dict) and not res['license_audit'].get('production_allowed'):
                exit_code = 1
        except ManualDownloadRequired as exc:
            sys.stderr.write(str(exc) + '\n')
            exit_code = 2
        except (ZipSecurityError, FileNotFoundError, RuntimeError, ValueError) as exc:
            sys.stderr.write(f'Error processing {pack_id}: {exc}\n')
            exit_code = 1

    if results:
        sys.stdout.write(json.dumps(results, ensure_ascii=False, indent=2) + '\n')
    return exit_code


if __name__ == '__main__':
    sys.exit(main())
