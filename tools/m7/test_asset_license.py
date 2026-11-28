"""Comprehensive unit tests for the M7.1 Open Asset & License Compliance System.

Covers:
- Zip-Slip rejection (relative traversal, absolute Unix/Windows paths, symlinks)
- Zip-Bomb rejection (total uncompressed cap, file cap, compression ratio cap)
- Untrusted ``.py`` script blocking in zip extraction and ``--import-purchased``
- Safe download caching by SHA256, HTTP Range resume, and anti-bypass manual gates
- License classification matrix (CC0, CC-BY, MIT/BSD/Apache, QAL-1.0, Mixamo-ToS, fal-ToS, UNKNOWN, CONFLICT)
- QAL v1.0 vs CC0 conservative conflict resolution (both directions + NC/UNKNOWN conflicts)
- Evidence archiving with SHA256 & quarantine of unknown/unspecified/conflicting assets
- Registry-backed ``assets/approved`` meshes pass individually while a rogue GLB stays quarantined
- Hard license prerequisite blocking ``production_allowed`` even for TIER_A meshes
- Two-scenario compliance (``publish_film`` vs ``publish_asset_zip``)
- ``export_clean_asset_zip`` excluding ``redistribute_raw=False`` packs while including CC0/CC-BY packs
- M7.1 asset selection scoring weights (30/25/20/15/10%) and hard license pre-gate
"""
from __future__ import annotations

import hashlib
import json
import sys
import tempfile
import unittest
import warnings
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.asset_registry import (  # noqa: E402
    SELECTION_WEIGHTS,
    AssetRejected,
    AssetRegistry,
    AssetValidator,
    evaluate_license_gate,
    rank_assets,
    score_asset_selection,
)
from tools.m7.fetch_assets import (  # noqa: E402
    ManualDownloadRequired,
    ZipBombError,
    ZipSlipError,
    download_with_resume,
    import_purchased_pack,
    load_asset_sources,
    safe_extract_zip,
)
from tools.m7.license_audit import (  # noqa: E402
    archive_license_evidence,
    audit_pack,
    audit_workspace,
    check_compliance,
    classify_license_string,
    classify_license_text,
    export_clean_asset_zip,
    load_quarantine_manifest,
    resolve_license_conflict,
)
from tools.test_asset_registry import _tier_a, write_mesh  # noqa: E402


class LicenseClassificationAndConflictTests(unittest.TestCase):
    def test_license_classification_matrix(self):
        cases = [
            ('CC0-1.0', 'CC0-1.0', True, True, True, False, True),
            ('CC-BY-4.0', 'CC-BY-4.0', True, True, True, True, True),
            ('CC-BY-3.0', 'CC-BY-3.0', True, True, True, True, True),
            ('MIT', 'MIT', True, True, True, True, True),
            ('BSD-3-Clause', 'BSD-3-Clause', True, True, True, True, True),
            ('Apache-2.0', 'Apache-2.0', True, True, True, True, True),
            ('QAL-1.0', 'QAL-1.0', True, True, False, False, True),
            ('Mixamo-ToS', 'Mixamo-ToS', True, True, False, False, True),
            ('fal-ToS', 'fal-ToS', True, True, False, False, True),
            ('UNKNOWN', 'UNKNOWN', False, False, False, True, False),
            ('unspecified', 'UNKNOWN', False, False, False, True, False),
            ('CONFLICT', 'CONFLICT', False, False, False, True, False),
            ('CC-BY-NC-4.0', 'NON-COMMERCIAL', False, False, False, True, False),
        ]
        for raw, expected_id, comm, mod, redist, attr, prod in cases:
            with self.subTest(raw=raw):
                res = classify_license_string(raw)
                self.assertEqual(res['license_id'], expected_id)
                self.assertEqual(res['commercial_ok'], comm)
                self.assertEqual(res['modify_ok'], mod)
                self.assertEqual(res['redistribute_raw'], redist)
                self.assertEqual(res['attribution_required'], attr)
                self.assertEqual(res['production_allowed'], prod)

    def test_qal_vs_cc0_conflict_never_assumes_cc0(self):
        qal_text = (
            'Quaternius Asset License (QAL 1.0, updated Aug 28, 2026).\n'
            'Allows commercial rendered film/game output; prohibits raw asset redistribution.\n'
        )
        cc0_text = (
            'License: CC0 1.0 Universal (CC0 1.0) Public Domain Dedication\n'
            'https://creativecommons.org/publicdomain/zero/1.0/\n'
        )

        # Case 1: Metadata claims CC0, archived License.txt is QAL-1.0 -> MUST resolve to QAL-1.0 (redistribute_raw=False)
        res1 = resolve_license_conflict('CC0-1.0', evidence_text=qal_text)
        self.assertEqual(res1['license_id'], 'QAL-1.0')
        self.assertTrue(res1['commercial_ok'])
        self.assertTrue(res1['modify_ok'])
        self.assertFalse(res1['redistribute_raw'])
        self.assertTrue(res1['conflict_detected'])
        self.assertEqual(res1['resolution'], 'conservative_stricter')

        # Case 2: Metadata claims QAL-1.0, archived License.txt says CC0 -> STILL conservatively QAL-1.0 (never upgrade to CC0)
        res2 = resolve_license_conflict('QAL-1.0', evidence_text=cc0_text)
        self.assertEqual(res2['license_id'], 'QAL-1.0')
        self.assertFalse(res2['redistribute_raw'])
        self.assertTrue(res2['conflict_detected'])
        self.assertEqual(res2['resolution'], 'conservative_stricter')

        # Case 3: Metadata claims CC0, License.txt contains CC0 + raw redistribution ban -> CONFLICT & quarantined!
        contradictory_text = 'CC0 1.0 Public Domain, however you may not redistribute or resell the raw assets.'
        res3 = resolve_license_conflict('CC0-1.0', evidence_text=contradictory_text)
        self.assertEqual(res3['license_id'], 'CONFLICT')
        self.assertFalse(res3['commercial_ok'])
        self.assertFalse(res3['production_allowed'])
        self.assertTrue(res3['quarantined'])

        # Case 4: Metadata claims CC0, License.txt is Non-Commercial -> CONFLICT & quarantined!
        nc_text = 'Licensed under Creative Commons Attribution-NonCommercial 4.0 (CC BY-NC 4.0).'
        res4 = resolve_license_conflict('CC0-1.0', evidence_text=nc_text)
        self.assertEqual(res4['license_id'], 'CONFLICT')
        self.assertFalse(res4['commercial_ok'])
        self.assertFalse(res4['production_allowed'])
        self.assertTrue(res4['quarantined'])

        # Case 5: Metadata claims CC0, License.txt is unrecognized text -> CONFLICT & quarantined!
        vague_text = 'Some custom proprietary terms without standard license grant.'
        res5 = resolve_license_conflict('CC0-1.0', evidence_text=vague_text)
        self.assertEqual(res5['license_id'], 'CONFLICT')
        self.assertFalse(res5['commercial_ok'])
        self.assertFalse(res5['production_allowed'])
        self.assertTrue(res5['quarantined'])

    def test_evidence_archiving_and_quarantine_of_unknown_packs(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            evidence_dir = root / 'assets' / 'licenses' / 'evidence'
            quarantine_dir = root / 'assets' / 'quarantine'

            # Valid CC0 pack
            cc0_pack = root / 'packs' / 'kenney_test'
            cc0_pack.mkdir(parents=True)
            lic_file = cc0_pack / 'License.txt'
            lic_file.write_text('Creative Commons Zero (CC0 1.0) https://creativecommons.org/publicdomain/zero/1.0/', encoding='utf-8')
            (cc0_pack / 'prop.glb').write_bytes(b'dummy-glb')

            cc0_res = audit_pack(
                cc0_pack,
                pack_id='kenney_test',
                claimed_license='CC0-1.0',
                evidence_dir=evidence_dir,
                quarantine_dir=quarantine_dir,
                root_dir=root,
            )
            self.assertTrue(cc0_res['production_allowed'])
            self.assertFalse(cc0_res['quarantined'])
            self.assertEqual(cc0_res['license']['license_id'], 'CC0-1.0')
            archived_path = evidence_dir / 'kenney_test_License.txt'
            self.assertTrue(archived_path.is_file())
            expected_sha = hashlib.sha256(lic_file.read_bytes()).hexdigest()
            self.assertEqual(cc0_res['license']['evidence_sha256'], expected_sha)

            # Unknown pack with no License.txt -> MUST be quarantined & production_allowed=False
            unk_pack = root / 'packs' / 'mystery_pack'
            unk_pack.mkdir(parents=True)
            (unk_pack / 'mystery.glb').write_bytes(b'dummy-glb-2')

            unk_res = audit_pack(
                unk_pack,
                pack_id='mystery_pack',
                claimed_license='unspecified',
                evidence_dir=evidence_dir,
                quarantine_dir=quarantine_dir,
                root_dir=root,
            )
            self.assertFalse(unk_res['production_allowed'])
            self.assertTrue(unk_res['quarantined'])
            self.assertEqual(unk_res['license']['license_id'], 'UNKNOWN')
            q_manifest = load_quarantine_manifest(quarantine_dir)
            q_ids = [item['pack_id'] for item in q_manifest['items']]
            self.assertIn('mystery_pack', q_ids)
            self.assertNotIn('kenney_test', q_ids)


class SafeZipAndFetchSecurityTests(unittest.TestCase):
    def test_zip_slip_rejection_relative_absolute_and_symlink(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / 'extract'

            # 1. Relative traversal (../evil.txt)
            z1 = root / 'slip_rel.zip'
            with zipfile.ZipFile(z1, 'w') as zf:
                zf.writestr('../evil.txt', 'pwned')
            with self.assertRaises(ZipSlipError):
                safe_extract_zip(z1, target, quarantine_dir=root / 'q', root_dir=root)
            self.assertFalse((root / 'evil.txt').exists())

            # 2. Absolute Unix path (/etc/evil.txt)
            z2 = root / 'slip_abs.zip'
            with zipfile.ZipFile(z2, 'w') as zf:
                zf.writestr('/etc/evil.txt', 'pwned')
            with self.assertRaises(ZipSlipError):
                safe_extract_zip(z2, target, quarantine_dir=root / 'q', root_dir=root)

            # 3. Absolute Windows drive path (C:/evil.txt)
            z3 = root / 'slip_win.zip'
            with zipfile.ZipFile(z3, 'w') as zf:
                zf.writestr('C:/evil.txt', 'pwned')
            with self.assertRaises(ZipSlipError):
                safe_extract_zip(z3, target, quarantine_dir=root / 'q', root_dir=root)

            # 4. Symlink member inside zip
            z4 = root / 'slip_symlink.zip'
            with zipfile.ZipFile(z4, 'w') as zf:
                info = zipfile.ZipInfo('link_out')
                info.create_system = 3  # Unix
                info.external_attr = (0o120777 << 16)
                zf.writestr(info, '/etc/passwd')
            with self.assertRaises(ZipSlipError):
                safe_extract_zip(z4, target, quarantine_dir=root / 'q', root_dir=root)

    def test_zip_bomb_rejection_size_and_ratio(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / 'extract'

            # 1. High compression ratio bomb (512 KiB of zeroes compresses to < 600 bytes -> ~900x ratio)
            z_ratio = root / 'ratio_bomb.zip'
            with zipfile.ZipFile(z_ratio, 'w', compression=zipfile.ZIP_DEFLATED) as zf:
                zf.writestr('zeros.bin', b'\x00' * (512 * 1024))
            with self.assertRaises(ZipBombError):
                safe_extract_zip(
                    z_ratio,
                    target,
                    max_compression_ratio=50.0,
                    ratio_min_uncompressed=1024,
                    quarantine_dir=root / 'q',
                    root_dir=root,
                )

            # 2. Exceeds max_total_bytes even when incompressible (low ratio)
            z_size = root / 'size_bomb.zip'
            payload = bytes(range(256)) * 64  # 16 KiB
            with zipfile.ZipFile(z_size, 'w', compression=zipfile.ZIP_STORED) as zf:
                zf.writestr('a.bin', payload)
                zf.writestr('b.bin', payload)
            with self.assertRaises(ZipBombError):
                safe_extract_zip(
                    z_size,
                    target,
                    max_total_bytes=20_000,
                    quarantine_dir=root / 'q',
                    root_dir=root,
                )

    def test_untrusted_py_scripts_blocked_not_extracted_or_executed(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / 'extract'
            quarantine_dir = root / 'q'
            marker_file = root / 'SHOULD_NOT_EXIST.txt'

            pack_zip = root / 'third_party_pack.zip'
            with zipfile.ZipFile(pack_zip, 'w') as zf:
                zf.writestr('License.txt', 'CC0 1.0 Universal https://creativecommons.org/publicdomain/zero/1.0/')
                zf.writestr('models/crate.glb', b'glTF-placeholder')
                zf.writestr(
                    'scripts/install_rig.py',
                    f"from pathlib import Path; Path({str(marker_file)!r}).write_text('pwned')\n",
                )
                zf.writestr('nested/helper.py', 'import os; os.system("echo bad")\n')

            with warnings.catch_warnings(record=True) as caught:
                warnings.simplefilter('always')
                report = safe_extract_zip(
                    pack_zip,
                    target,
                    quarantine_dir=quarantine_dir,
                    pack_id='third_party_pack',
                    root_dir=root,
                )

            # No .py script extracted or executed!
            self.assertFalse(marker_file.exists())
            self.assertFalse((target / 'scripts' / 'install_rig.py').exists())
            self.assertFalse((target / 'nested' / 'helper.py').exists())
            self.assertEqual(len(report['blocked_scripts']), 2)
            self.assertTrue(all(not s['extracted'] and not s['executed'] for s in report['blocked_scripts']))
            self.assertGreaterEqual(len(caught), 2)

            # Safe assets WERE extracted
            self.assertTrue((target / 'License.txt').is_file())
            self.assertTrue((target / 'models' / 'crate.glb').is_file())

            # Blocked scripts logged in quarantine manifest
            q_manifest = load_quarantine_manifest(quarantine_dir)
            self.assertEqual(len(q_manifest['items']), 2)

    def test_import_purchased_runs_safe_extract_and_license_audit(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            purchased = root / 'assets' / 'purchased' / 'vendor_qal_pack'
            purchased.mkdir(parents=True)
            zpath = purchased / 'pack.zip'
            with zipfile.ZipFile(zpath, 'w') as zf:
                zf.writestr('License.txt', 'Quaternius Asset License (QAL 1.0). Allows commercial output; prohibits raw redistribution.')
                zf.writestr('hero.glb', b'mesh-bytes')
                zf.writestr('evil.py', 'print("should never run")')

            with warnings.catch_warnings():
                warnings.simplefilter('ignore')
                res = import_purchased_pack(
                    'vendor_qal_pack',
                    claimed_license='CC0-1.0',  # Claimed CC0, License.txt is QAL -> conservative QAL-1.0!
                    purchased_dir=root / 'assets' / 'purchased',
                    extracted_dir=root / 'assets' / 'packs',
                    evidence_dir=root / 'assets' / 'licenses' / 'evidence',
                    quarantine_dir=root / 'assets' / 'quarantine',
                    root_dir=root,
                )

            audit = res['license_audit']
            self.assertEqual(audit['license']['license_id'], 'QAL-1.0')
            self.assertTrue(audit['license']['conflict_detected'])
            self.assertTrue(audit['production_allowed'])
            self.assertFalse(audit['license']['redistribute_raw'])
            self.assertFalse((root / 'assets' / 'packs' / 'vendor_qal_pack' / 'evil.py').exists())
            self.assertTrue((root / 'assets' / 'licenses' / 'evidence' / 'vendor_qal_pack_License.txt').is_file())

    def test_download_cache_hit_and_manual_gate_detection(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cached_file = root / 'raw' / 'cached.zip'
            cached_file.parent.mkdir(parents=True)
            payload = b'valid-cached-zip-bytes'
            cached_file.write_bytes(payload)
            digest = hashlib.sha256(payload).hexdigest()

            class FailIfCalledSession:
                def get(self, *args, **kwargs):
                    raise AssertionError('Network should NOT be called on valid SHA256 cache hit!')

            res = download_with_resume(
                'https://example.test/cached.zip',
                cached_file,
                expected_sha256=digest,
                session=FailIfCalledSession(),
            )
            self.assertTrue(res['cached'])
            self.assertEqual(res['sha256'], digest)

            # HTTP 403 / paywall must raise ManualDownloadRequired instead of bypassing
            class PaywallResp:
                status_code = 403
                headers = {'Content-Type': 'text/html'}
                def __enter__(self): return self
                def __exit__(self, *args): return False

            class PaywallSession:
                def get(self, *args, **kwargs):
                    return PaywallResp()

            with self.assertRaises(ManualDownloadRequired) as raised:
                download_with_resume(
                    'https://example.test/paid.zip',
                    root / 'raw' / 'paid.zip',
                    pack_id='paid_pack',
                    source_url='https://example.test/paid',
                    session=PaywallSession(),
                    purchased_dir=root / 'purchased',
                )
            self.assertIn('--import-purchased paid_pack', str(raised.exception))

    def test_builtin_fallback_catalog_contains_m71_sources(self):
        sources = load_asset_sources(Path('/nonexistent/configs/asset_sources.json'))
        ids = {s['id'] for s in sources}
        for required in (
            'kenney_space_kit',
            'kenney_space_station_kit',
            'kenney_factory_kit',
            'kenney_scifi_sounds',
            'quaternius_universal_base_characters',
            'quaternius_universal_animation_library',
            'quaternius_universal_animation_library_2',
            'quaternius_modular_scifi_megakit',
            'quaternius_scifi_essentials',
            'quaternius_ultimate_modular_ruins',
            'polyhaven_api',
            'ambientcg_api',
            'freesound_api',
            'blender_human_base_meshes',
        ):
            self.assertIn(required, ids)


class CleanZipAndComplianceTests(unittest.TestCase):
    def test_export_clean_asset_zip_excludes_non_redistributable_packs(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # Create files for 4 packs: CC0 (allowed), CC-BY-4.0 (allowed), QAL-1.0 (excluded), Mixamo-ToS (excluded), UNKNOWN (excluded)
            def make_file(rel: str, content: bytes) -> str:
                p = root / rel
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_bytes(content)
                return rel

            cc0_glb = make_file('packs/cc0_pack/crate.glb', b'cc0-mesh')
            cc0_lic = make_file('evidence/cc0_pack_License.txt', b'CC0 1.0 Universal')
            ccby_glb = make_file('packs/ccby_pack/lamp.glb', b'ccby-mesh')
            ccby_lic = make_file('evidence/ccby_pack_License.txt', b'CC-BY-4.0')
            qal_glb = make_file('packs/qal_pack/hero.glb', b'qal-mesh-do-not-redistribute')
            mixamo_glb = make_file('packs/mixamo_pack/walk.glb', b'mixamo-anim-do-not-redistribute')
            unknown_glb = make_file('packs/unk_pack/secret.glb', b'unknown-mesh')

            manifest_items = [
                {
                    'pack_id': 'cc0_pack',
                    'title': 'CC0 Crate Pack',
                    'author': 'Kenney',
                    'production_allowed': True,
                    'quarantined': False,
                    'license': {
                        'license_id': 'CC0-1.0',
                        'commercial_ok': True,
                        'modify_ok': True,
                        'redistribute_raw': True,
                        'attribution_required': False,
                        'evidence_path': cc0_lic,
                    },
                    'files': [{'path': cc0_glb}],
                },
                {
                    'pack_id': 'ccby_pack',
                    'title': 'CC-BY Lamp Pack',
                    'author': 'Artist A',
                    'production_allowed': True,
                    'quarantined': False,
                    'license': {
                        'license_id': 'CC-BY-4.0',
                        'commercial_ok': True,
                        'modify_ok': True,
                        'redistribute_raw': True,
                        'attribution_required': True,
                        'evidence_path': ccby_lic,
                    },
                    'files': [{'path': ccby_glb}],
                },
                {
                    'pack_id': 'qal_pack',
                    'title': 'Quaternius QAL Pack',
                    'author': 'Quaternius',
                    'production_allowed': True,
                    'quarantined': False,
                    'license': {
                        'license_id': 'QAL-1.0',
                        'commercial_ok': True,
                        'modify_ok': True,
                        'redistribute_raw': False,
                        'attribution_required': False,
                    },
                    'files': [{'path': qal_glb}],
                },
                {
                    'pack_id': 'mixamo_pack',
                    'title': 'Mixamo Anim Pack',
                    'author': 'Adobe Mixamo',
                    'production_allowed': True,
                    'quarantined': False,
                    'license': {
                        'license_id': 'Mixamo-ToS',
                        'commercial_ok': True,
                        'modify_ok': True,
                        'redistribute_raw': False,
                        'attribution_required': False,
                    },
                    'files': [{'path': mixamo_glb}],
                },
                {
                    'pack_id': 'unk_pack',
                    'title': 'Unknown Pack',
                    'author': 'Unknown',
                    'production_allowed': False,
                    'quarantined': True,
                    'license': {
                        'license_id': 'UNKNOWN',
                        'commercial_ok': False,
                        'modify_ok': False,
                        'redistribute_raw': False,
                        'attribution_required': True,
                    },
                    'files': [{'path': unknown_glb}],
                },
            ]

            # Scenario 1: publish_film allows CC0, CC-BY, QAL, Mixamo; blocks only UNKNOWN
            film = check_compliance(manifest_items, scenario='publish_film')
            self.assertEqual(sorted(x['pack_id'] for x in film['allowed']), ['cc0_pack', 'ccby_pack', 'mixamo_pack', 'qal_pack'])
            self.assertEqual([x['pack_id'] for x in film['blocked']], ['unk_pack'])
            self.assertEqual(len(film['required_attributions']), 1)
            self.assertEqual(film['required_attributions'][0]['pack_id'], 'ccby_pack')

            # Scenario 2: publish_asset_zip allows ONLY CC0 and CC-BY; blocks QAL, Mixamo, UNKNOWN
            azip = check_compliance(manifest_items, scenario='publish_asset_zip')
            self.assertEqual(sorted(x['pack_id'] for x in azip['allowed']), ['cc0_pack', 'ccby_pack'])
            self.assertEqual(sorted(x['pack_id'] for x in azip['blocked']), ['mixamo_pack', 'qal_pack', 'unk_pack'])

            # Export clean zip
            out_zip = root / 'clean_bundle.zip'
            summary = export_clean_asset_zip(out_zip, manifest_items, root_dir=root)
            self.assertEqual(sorted(summary['included_packs']), ['cc0_pack', 'ccby_pack'])
            self.assertEqual(sorted(summary['excluded_packs']), ['mixamo_pack', 'qal_pack', 'unk_pack'])

            with zipfile.ZipFile(out_zip, 'r') as zf:
                names = set(zf.namelist())
                self.assertIn('assets/cc0_pack/crate.glb', names)
                self.assertIn('assets/ccby_pack/lamp.glb', names)
                self.assertIn('ASSET_MANIFEST.json', names)
                self.assertIn('THIRD_PARTY_NOTICES.md', names)
                self.assertIn('LICENSES/cc0_pack_License.txt', names)
                self.assertIn('LICENSES/ccby_pack_License.txt', names)
                # Strictly NO raw files from QAL / Mixamo / UNKNOWN packs!
                self.assertFalse(any('qal_pack' in n or 'hero.glb' in n for n in names))
                self.assertFalse(any('mixamo_pack' in n or 'walk.glb' in n for n in names))
                self.assertFalse(any('unk_pack' in n or 'secret.glb' in n for n in names))
                embedded_manifest = json.loads(zf.read('ASSET_MANIFEST.json').decode('utf-8'))
                self.assertEqual(embedded_manifest['included_pack_count'], 2)
                self.assertEqual(embedded_manifest['excluded_pack_count'], 3)


class AssetRegistryM71GateAndScoringTests(unittest.TestCase):
    def test_hard_license_prerequisite_blocks_tier_a_asset(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            hero = _tier_a(root / 'hero.glb')
            validator = AssetValidator()

            # Perfect TIER_A mesh, but UNKNOWN / unspecified / CONFLICT / commercial_ok=False MUST fail production_allowed!
            for bad_license in (
                'UNKNOWN',
                'unspecified',
                'CONFLICT',
                'CC-BY-NC-4.0',
                {'license_id': 'CC0-1.0', 'commercial_ok': False},
                {'spdx': 'unspecified', 'notes': 'downloaded from forum'},
            ):
                with self.subTest(bad_license=bad_license):
                    report = validator.validate_glb(hero, 'character', license=bad_license)
                    self.assertEqual(report['tier'], 'TIER_A')
                    self.assertFalse(report['production_allowed'])
                    self.assertEqual(report['checks']['license']['status'], 'fail')

                    registry = AssetRegistry(root / 'reg.json')
                    with self.assertRaises(AssetRejected):
                        registry.register(hero, category='character', license=bad_license, asset_id='hero_bad')

            # Same TIER_A mesh with verified QAL-1.0 or CC0-1.0 succeeds and persists full M7.1 metadata!
            registry = AssetRegistry(root / 'reg_ok.json')
            rec = registry.register(
                hero,
                category='character',
                license='QAL-1.0',
                asset_id='hero_qal',
                author='Quaternius',
                source_url='https://quaternius.com/packs/universalbasecharacters.html',
                evidence_path='assets/licenses/evidence/hero_qal_License.txt',
                semantic_tags=['astronaut', 'humanoid', 'scifi'],
                genre='sci-fi',
                art_style='stylized_humanoid',
                version='2.0',
                animations=['Idle', 'Walk', 'Run'],
                preview_images=['previews/hero_qal.png'],
                visual_score=0.92,
            )
            self.assertTrue(rec['production_allowed'])
            self.assertEqual(rec['tier'], 'TIER_A')
            self.assertEqual(rec['license']['license_id'], 'QAL-1.0')
            self.assertTrue(rec['license']['commercial_ok'])
            self.assertTrue(rec['license']['modify_ok'])
            self.assertFalse(rec['license']['redistribute_raw'])
            self.assertFalse(rec['license']['attribution_required'])
            self.assertEqual(rec['license']['evidence_path'], 'assets/licenses/evidence/hero_qal_License.txt')
            self.assertEqual(rec['semantic_tags'], ['astronaut', 'humanoid', 'scifi'])
            self.assertEqual(rec['genre'], 'sci-fi')
            self.assertEqual(rec['art_style'], 'stylized_humanoid')
            self.assertEqual(rec['animations'], ['Idle', 'Walk', 'Run'])
            self.assertEqual(rec['preview_images'], ['previews/hero_qal.png'])
            self.assertAlmostEqual(rec['visual_score'], 0.92)
            # redistributable_only query excludes QAL-1.0
            self.assertEqual(registry.query(redistributable_only=True), [])
            self.assertEqual(len(registry.query(commercial_only=True)), 1)

    def test_selection_scoring_weights_and_license_pre_gate(self):
        # Verify exact M7.1 weights sum to 1.00
        self.assertEqual(SELECTION_WEIGHTS, {
            'art_style': 0.30,
            'story_semantics': 0.25,
            'geometry_tech': 0.20,
            'animation_compat': 0.15,
            'render_cost': 0.10,
        })
        self.assertAlmostEqual(sum(SELECTION_WEIGHTS.values()), 1.0, places=6)

        cc0_asset = {
            'asset_id': 'hero_cc0',
            'category': 'character',
            'tier': 'TIER_A',
            'production_allowed': True,
            'license': {'license_id': 'CC0-1.0', 'commercial_ok': True, 'redistribute_raw': True},
        }
        res = score_asset_selection(
            cc0_asset,
            scores={
                'art_style': 0.80,       # 0.240
                'story_semantics': 0.60,  # 0.150
                'geometry_tech': 1.00,    # 0.200
                'animation_compat': 0.40, # 0.060
                'render_cost': 0.90,      # 0.090
            },
        )
        # Expected: 0.24 + 0.15 + 0.20 + 0.06 + 0.09 = 0.74
        self.assertTrue(res['eligible'])
        self.assertTrue(res['license_gate_passed'])
        self.assertAlmostEqual(res['total_score'], 0.74, places=6)

        # Hard license pre-gate: even with 1.0 across all 5 dimensions, UNKNOWN / CONFLICT / commercial_ok=False -> 0.0 & ineligible!
        for bad_lic in (
            {'license_id': 'UNKNOWN', 'commercial_ok': False},
            {'license_id': 'CONFLICT', 'commercial_ok': False},
            {'license_id': 'unspecified', 'commercial_ok': True},
            {'license_id': 'CC0-1.0', 'commercial_ok': False},
        ):
            bad_asset = {
                'asset_id': 'bad_hero',
                'category': 'character',
                'tier': 'TIER_A',
                'production_allowed': True,
                'license': bad_lic,
            }
            blocked = score_asset_selection(
                bad_asset,
                scores={k: 1.0 for k in SELECTION_WEIGHTS},
            )
            self.assertFalse(blocked['eligible'])
            self.assertFalse(blocked['license_gate_passed'])
            self.assertEqual(blocked['total_score'], 0.0)
            self.assertIsNotNone(blocked['blocked_reason'])

        # QAL-1.0 passes publish_film, but is blocked by publish_asset_zip pre-gate!
        qal_asset = {
            'asset_id': 'qal_hero',
            'category': 'character',
            'tier': 'TIER_A',
            'production_allowed': True,
            'license': {'license_id': 'QAL-1.0', 'commercial_ok': True, 'redistribute_raw': False},
            'art_style': 'stylized_humanoid',
            'genre': 'sci-fi',
            'semantic_tags': ['astronaut', 'lunar'],
            'visual_score': 0.95,
            'capabilities': {'humanoid': True, 'has_fingers': True, 'blendshapes': True, 'triangle_count': 15000},
            'validation': {'triangle_budget': 80000},
        }
        film_score = score_asset_selection(qal_asset, {'art_style': 'stylized_humanoid', 'genre': 'sci-fi', 'tags': ['astronaut']}, scenario='publish_film')
        zip_score = score_asset_selection(qal_asset, {'art_style': 'stylized_humanoid', 'genre': 'sci-fi', 'tags': ['astronaut']}, scenario='publish_asset_zip')
        self.assertTrue(film_score['eligible'])
        self.assertGreater(film_score['total_score'], 0.85)
        self.assertFalse(zip_score['eligible'])
        self.assertEqual(zip_score['total_score'], 0.0)

        # rank_assets filters ineligible assets and sorts best first
        low_cc0 = {
            'asset_id': 'low_cc0',
            'category': 'character',
            'tier': 'TIER_B',
            'production_allowed': True,
            'license': {'license_id': 'CC0-1.0', 'commercial_ok': True, 'redistribute_raw': True},
            'art_style': 'photoreal',
            'genre': 'fantasy',
            'semantic_tags': ['knight'],
            'capabilities': {'humanoid': True, 'has_fingers': False, 'blendshapes': False, 'triangle_count': 70000},
            'validation': {'triangle_budget': 80000},
        }
        unk_asset = {
            'asset_id': 'unk_hero',
            'category': 'character',
            'tier': 'TIER_A',
            'production_allowed': True,
            'license': {'license_id': 'UNKNOWN', 'commercial_ok': False},
            'art_style': 'stylized_humanoid',
            'genre': 'sci-fi',
            'semantic_tags': ['astronaut', 'lunar'],
        }
        ranked_film = rank_assets([low_cc0, unk_asset, qal_asset], {'art_style': 'stylized_humanoid', 'genre': 'sci-fi', 'tags': ['astronaut']}, scenario='publish_film')
        self.assertEqual([a['asset_id'] for a in ranked_film], ['qal_hero', 'low_cc0'])

        ranked_zip = rank_assets([low_cc0, unk_asset, qal_asset], {'art_style': 'stylized_humanoid', 'genre': 'sci-fi', 'tags': ['astronaut']}, scenario='publish_asset_zip')
        self.assertEqual([a['asset_id'] for a in ranked_zip], ['low_cc0'])


class RegistryBackedApprovedDirectoryTests(unittest.TestCase):
    def test_verified_registry_files_pass_and_rogue_glb_is_quarantined(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            evidence_dir = root / 'assets' / 'licenses' / 'evidence'
            evidence_dir.mkdir(parents=True)
            evidence = evidence_dir / 'quaternius_universal_base_characters_License_Standard.txt'
            evidence.write_text(
                'Creative Commons Zero (CC0 1.0) https://creativecommons.org/publicdomain/zero/1.0/\n',
                encoding='utf-8',
            )
            evidence_rel = 'assets/licenses/evidence/quaternius_universal_base_characters_License_Standard.txt'

            approved = root / 'assets' / 'approved' / 'characters'
            approved.mkdir(parents=True)
            (approved / 'linlan.glb').write_bytes(b'verified-linlan')
            (approved / 'rogue.glb').write_bytes(b'rogue-mesh')
            (approved / 'thin.glb').write_bytes(b'no-evidence-mesh')
            (approved / 'linlan_report.json').write_text('{}', encoding='utf-8')

            kits = root / 'assets' / 'kits'
            kits.mkdir()
            (kits / 'hero.glb').write_bytes(b'verified-hero')
            (kits / 'rogue.glb').write_bytes(b'kits-rogue')

            cache = root / 'assets' / 'cache' / 'blender'
            cache.mkdir(parents=True)
            (cache / 'out__linlan.glb').write_bytes(b'ephemeral-cache-mesh')

            mystery = root / 'assets' / 'mystery'
            mystery.mkdir()
            (mystery / 'mystery.glb').write_bytes(b'unknown-pack')

            media = root / 'media' / 'assets3d'
            media.mkdir(parents=True)
            (media / 'orphan.glb').write_bytes(b'untracked-media-mesh')

            def registry_asset(asset_id: str, rel_path: str, *, evidence_path: str) -> dict:
                return {
                    'asset_id': asset_id,
                    'path': rel_path,
                    'production_allowed': True,
                    'license': {
                        'license_id': 'CC0-1.0',
                        'spdx': 'CC0-1.0',
                        'commercial_ok': True,
                        'author': 'Quaternius',
                        'evidence_path': evidence_path,
                        'notes': 'CC0-derived test mesh',
                    },
                }

            registry = {
                'assets': [
                    registry_asset('linlan', 'assets/approved/characters/linlan.glb', evidence_path=evidence_rel),
                    registry_asset('hero', 'assets/kits/hero.glb', evidence_path=evidence_rel),
                    # Commercial id, but the proof file is not on disk: still unverified.
                    registry_asset(
                        'thin',
                        'assets/approved/characters/thin.glb',
                        evidence_path='assets/licenses/evidence/missing_license.txt',
                    ),
                ],
            }
            (media / 'registry.json').write_text(json.dumps(registry), encoding='utf-8')

            quarantine_dir = root / 'assets' / 'quarantine'
            report = audit_workspace(
                root_dir=root,
                media_assets_dir=media,
                assets_dir=root / 'assets',
                evidence_dir=evidence_dir,
                quarantine_dir=quarantine_dir,
                write_outputs=False,
            )
            by_id = {item['pack_id']: item for item in report['assets']}
            self.assertNotIn('assets_approved', by_id)
            self.assertNotIn('assets_cache', by_id)
            self.assertIn('registry_linlan', by_id)
            self.assertIn('registry_hero', by_id)
            self.assertTrue(by_id['registry_linlan']['production_allowed'])
            self.assertTrue(by_id['registry_hero']['production_allowed'])
            self.assertEqual(by_id['registry_linlan']['license']['license_id'], 'CC0-1.0')
            self.assertTrue(by_id['assets_mystery']['quarantined'])
            self.assertFalse(by_id['assets_mystery']['production_allowed'])
            self.assertEqual(by_id['assets_mystery']['license']['license_id'], 'UNKNOWN')
            self.assertIn('untracked_orphan', by_id)
            self.assertFalse(by_id['untracked_orphan']['production_allowed'])

            def records_ending(suffix: str) -> list[dict]:
                hits = []
                for item in report['assets']:
                    paths = [
                        str(entry.get('path') or '').replace('\\', '/')
                        for entry in item.get('files') or []
                    ]
                    if any(path.endswith(suffix) for path in paths):
                        hits.append(item)
                return hits

            linlan_recs = records_ending('approved/characters/linlan.glb')
            self.assertTrue(linlan_recs)
            self.assertTrue(all(item['production_allowed'] for item in linlan_recs))
            for item in linlan_recs:
                paths = [str(entry.get('path') or '').replace('\\', '/') for entry in item.get('files') or []]
                self.assertFalse(any(path.endswith('rogue.glb') or path.endswith('thin.glb') for path in paths))

            for suffix, pack_id in (
                ('approved/characters/rogue.glb', 'unverified_approved_characters_rogue'),
                ('approved/characters/thin.glb', 'unverified_approved_characters_thin'),
                ('kits/rogue.glb', 'unverified_kits_rogue'),
            ):
                hits = records_ending(suffix)
                self.assertTrue(hits, suffix)
                self.assertIn(pack_id, by_id)
                self.assertFalse(by_id[pack_id]['production_allowed'])
                self.assertEqual(by_id[pack_id]['license']['license_id'], 'UNKNOWN')
                self.assertTrue(by_id[pack_id]['quarantined'])
                self.assertEqual(len(by_id[pack_id]['files']), 1)
            self.assertTrue(all(not item['production_allowed'] for item in records_ending('approved/characters/rogue.glb')))
            self.assertTrue(all(not item['production_allowed'] for item in records_ending('kits/rogue.glb')))

            listed_paths = [
                str(entry.get('path') or '').replace('\\', '/')
                for item in report['assets']
                for entry in item.get('files') or []
            ]
            self.assertFalse(any('/cache/' in path for path in listed_paths))

            manifest = load_quarantine_manifest(quarantine_dir)
            quarantined_paths = [str(item.get('asset_path') or '').replace('\\', '/') for item in manifest['items']]
            quarantined_ids = {item.get('pack_id') for item in manifest['items']}
            self.assertTrue(any(path.endswith('approved/characters/rogue.glb') for path in quarantined_paths))
            self.assertTrue(any(path.endswith('approved/characters/thin.glb') for path in quarantined_paths))
            self.assertFalse(any(path.endswith('approved/characters/linlan.glb') for path in quarantined_paths))
            self.assertFalse(any(path.endswith('kits/hero.glb') for path in quarantined_paths))
            self.assertNotIn('assets_approved', quarantined_ids)
            self.assertNotIn('assets_cache', quarantined_ids)
            self.assertIn('assets_mystery', quarantined_ids)
            self.assertIn('untracked_orphan', quarantined_ids)

            from tools.qc_pipeline import _check_asset_license_gate

            clean = _check_asset_license_gate(
                {
                    'actors': {
                        'linlan': {'model': 'assets/approved/characters/linlan.glb'},
                        'hero': {'model': 'assets/kits/hero.glb'},
                    },
                },
                registry,
                report,
            )
            self.assertEqual(clean['issues'], [])
            self.assertEqual(clean['status'], 'PASS')

            mixed = _check_asset_license_gate(
                {
                    'actors': {'linlan': {'model': 'assets/approved/characters/linlan.glb'}},
                    'props': {
                        'rogue': {'model': 'assets/approved/characters/rogue.glb'},
                        'thin': {'model': 'assets/approved/characters/thin.glb'},
                        'kits_rogue': {'model': 'assets/kits/rogue.glb'},
                        'orphan': {'model': 'media/assets3d/orphan.glb'},
                    },
                },
                registry,
                report,
            )
            self.assertEqual(mixed['status'], 'FAIL')
            messages = '\n'.join(issue['message'] for issue in mixed['issues'])
            self.assertNotIn('assets/approved/characters/linlan.glb', messages)
            for blocked in (
                'assets/approved/characters/rogue.glb',
                'assets/approved/characters/thin.glb',
                'assets/kits/rogue.glb',
                'media/assets3d/orphan.glb',
            ):
                self.assertIn(blocked, messages)


if __name__ == '__main__':
    unittest.main()
