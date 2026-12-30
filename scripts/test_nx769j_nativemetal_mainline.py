"""Offline checks for the 24A446 NativeMetal mainline source and signed pair."""
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
import nx769j_metal_pair as carrier
import nx769j_nativemetal_mainline as mainline

BUILDER = ROOT / 'scripts/build-nx769j-nativemetal-ios27.py'
CORE = os.environ.get('NX769J_MAINLINE_CORE')
WORK = os.environ.get('NX769J_MAINLINE_WORK')
TB = mainline.TB_STACK
TB_PINS = {'NativeMetal': '7b8620cbd28a257d87d67d1ce3298dd4ad7f8911',
           'Adreno740': '0bd6c5e4528833401bd635224862c3f111587866'}
UPSTREAM = {'NativeMetal': '6e484f522ef620d1fa93a58a32f3f27ea054b43e',
            'Adreno740': '9bf9160945029173f2c64a688f8caed8d74927c5'}
ACTIVE = TB_PINS if TB else UPSTREAM
OTHER_PINS = ROOT/'scripts/data'/('nx769j-nativemetal-mainline.json' if TB else 'nx769j-nativemetal-tb710fu.json')


class Mainline(unittest.TestCase):
    def test_reviewed_core_preserves_signed_identity(self):
        signed = mainline.identity(mainline.pins())['core_revision']
        current = '44ed3bf26dbbb74b9711cd4b975dabee67ca78bf'
        self.assertTrue(mainline.matches_core(current, signed))
        self.assertTrue(mainline.matches_core(signed, signed))
        for checkout, source in [(current, current), (signed, current), ('0'*40, signed),
                                 ('0'*40, '0'*40), (current[:8], signed)]:
            self.assertFalse(mainline.matches_core(checkout, source))

    def test_source_contract(self):
        spec = mainline.pins()
        record = mainline.identity(spec)
        self.assertEqual(mainline.TB_REVISIONS, TB_PINS)
        self.assertEqual(record['nativemetal_revision'], ACTIVE['NativeMetal'])
        self.assertEqual(record['adreno740_revision'], ACTIVE['Adreno740'])
        self.assertEqual(record['core_revision'], 'fed8ee0afac76b60b02ef549c244bc39ec4dc63c')
        self.assertEqual(record['target'], 'ios-27.0.1-24A446')
        self.assertEqual(len(mainline.series(spec)), 12 if TB else 8)
        self.assertIs(record['ca_note'], True)
        self.assertEqual(set(spec['mesa_archives']), set(spec['mesa_archive_sha256']))
        self.assertEqual(len(spec['mesa_archives']), 9)
        self.assertEqual(spec['target']['architecture'], record['architecture'])
        self.assertNotEqual(mainline.marker(record),
                            mainline.marker(dict(record, kernel_abi_sha256='0'*64)))
        self.assertNotEqual(mainline.marker(record),
                            mainline.marker(dict(record, source_tree_sha256='0'*64)))

    def test_reject_cross_stack_identity(self):
        wrong = json.loads(OTHER_PINS.read_bytes())
        other = mainline.identity(wrong)
        current = mainline.identity(mainline.pins())
        for field in ('nativemetal_revision', 'adreno740_revision', 'kernel_abi_sha256',
                      'source_tree_sha256', 'patch_series_sha256'):
            self.assertNotEqual(current[field], other[field])
            changed = {**current, field: other[field]}
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, 'build identity'):
                mainline.verify_build(dict(mainline=changed, pins=mainline.pins()), {})
        with self.assertRaisesRegex(ValueError, 'build identity'):
            mainline.verify_build(dict(mainline=current, pins=wrong), {})

    def test_mainline_rejects_prebuilt_inputs_and_incomplete_modes(self):
        with tempfile.TemporaryDirectory() as tmp:
            for option in (['--skip-rust'], ['--skip-sign'], ['--probe-only'],
                           ['--rust-library', 'old.a'], ['--entitlements', 'different']):
                with self.subTest(option=option):
                    proc = subprocess.run([sys.executable, '-B', BUILDER, '--out', Path(tmp)/'output',
                                           *option], capture_output=True, text=True,
                                          env=dict(os.environ, NX769J_METAL_PROFILE='mainline'))
                    self.assertNotEqual(proc.returncode, 0)
                    self.assertIn('fresh complete signed arm64e build', proc.stderr)
            self.assertEqual(list(Path(tmp).iterdir()), [])

    def test_old_metadata_and_executable_relabeling(self):
        spec = mainline.pins()
        with self.assertRaisesRegex(ValueError, 'build identity'):
            mainline.verify_build({'mainline': dict(mainline.identity(spec), metal_profile='r272')}, {})
        manifest = dict(mainline=mainline.identity(spec), pins=spec, sdk='iPhoneOS26.5.sdk',
                        pac_boundary=dict(rewriter_sha256=spec['pac_rewriter']['sha256'],
                                          archive='libnative_metal_v2_ffi_pac.a',
                                          link_map='NativeAdrenoMetal.map'),
                        hardware_backend=dict(iokit_imports=['_IOServiceOpen', '_IOConnectCallStructMethod'],
                                              native_exports=['_nm_v2_device_create',
                                                              '_nm_pm4_a740_emit_batch_inprocess_borrowed']))
        with self.assertRaisesRegex(ValueError, 'Missing mainline marker'):
            mainline.verify_build(manifest, {carrier.PLUGIN: b'old', 'vktest': b'old'})
        with self.assertRaisesRegex(ValueError, 'Missing mainline marker'):
            mainline.verify_build(manifest, {carrier.PLUGIN: mainline.marker(manifest['mainline']),
                                             'vktest': b'old'})

    def test_tree_rejects_changed_and_extra_files(self):
        spec = mainline.pins()
        with tempfile.TemporaryDirectory() as tmp:
            where = Path(tmp)
            src = where / 'source.cpp'
            src.write_bytes(b'example')
            spec.update(source_count=1, source_tree_sha256=mainline.fingerprint(mainline.tree(where)))
            (where / mainline.STAMP).write_text(json.dumps(mainline.identity(spec)))
            with patch.object(mainline, 'pins', return_value=spec):
                self.assertEqual(mainline.verify_source(where, spec), mainline.identity(spec))
                src.write_bytes(b'changed')
                with self.assertRaisesRegex(ValueError, 'tree mismatch'):
                    mainline.verify_source(where, spec)
                src.write_bytes(b'example')
                (where / 'unknown.a').write_bytes(b'old')
                with self.assertRaisesRegex(ValueError, 'tree mismatch'):
                    mainline.verify_source(where, spec)

    @unittest.skipUnless(CORE, 'Set NX769J_MAINLINE_CORE to the merged checkout')
    def test_pinned_gitlinks_and_upstream_semantics(self):
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp)/'source'
            core = Path(CORE)
            def git(repo, *args):
                return subprocess.check_output(['git', '-C', repo, *args])
            def heads():
                return {name: git(core/'drivers'/name, 'rev-parse', 'HEAD').decode().strip()
                        for name in UPSTREAM}
            self.assertEqual(heads(), UPSTREAM)
            for name, commit in UPSTREAM.items():
                self.assertEqual(git(core, 'ls-tree', 'HEAD', 'drivers/'+name).decode().split(),
                                 ['160000', 'commit', commit, 'drivers/'+name])
            # The live ABI file belongs to the unmodified upstream checkout.
            # Only the explicit TB workflow may use the alternate Git blob.
            adreno = core/'drivers/Adreno740'
            tb_abi = Path(tmp)/'NativeAdrenoABI.h'
            tb_abi.write_bytes(git(adreno, 'show', TB_PINS['Adreno740']+':NativeAdrenoABI.h'))
            upstream_abi = adreno/'NativeAdrenoABI.h'
            abi, wrong = (tb_abi, upstream_abi) if TB else (upstream_abi, tb_abi)
            with self.assertRaisesRegex(ValueError, 'Kernel driver ABI mismatch'):
                mainline.stage(core, wrong, dest)
            self.assertFalse(dest.exists())
            self.assertEqual(mainline.stage(core, abi, dest), mainline.identity(mainline.pins()))
            self.assertEqual(heads(), UPSTREAM)
            mm = (dest/'objc/NativeAdrenoMetalV2/NativeAdrenoMetalV2.mm').read_text()
            specific = (('nm_v2_sync_shadow_read_enabled', 'e->_isSharedRead = canShareReadLocked(e);',
                         'kNMV2YCbCrMetalLib', 'ycbcr_convert_blob.h') if TB else
                        ('nm_air_cache_load_ex', 'NMV2UbwcAnchorCtorGuard'))
            for text in ('nm_v2_bootarg_set("ca-triple-buffer=0")', 'nm_v2_resolve_iosurface_rot_mode',
                         '_airInFlightMu', 'nm_air_shader_clone', 'nx_native_present::start', 'rgb444TwoPlane',
                         'nx_client_enabled()', 'nx_sync_writer(', 'nx_linear_poster()', *specific):
                self.assertIn(text, mm, text)
            for text in ('kNXCompileLimit', 'nm_v2_batch_mark_nx_scanout', 'nm_air_cache_prewarm('):
                self.assertNotIn(text, mm)
            rust = (dest/'rust/backend-xnu-adreno/src/lib.rs').read_bytes()
            self.assertEqual(rust, git(core/'drivers/NativeMetal', 'show',
                                      ACTIVE['NativeMetal']+':rust/backend-xnu-adreno/src/lib.rs'))
            self.assertNotIn(b'nx_scope_prepared', rust)
            self.assertIn(b'manifest_flex_active', rust)
            lease = (dest/'objc/NativeAdrenoMetalV2/NativeGopScanout.h').read_text()
            self.assertLess(lease.index('status = c.complete(s.sequence,'), lease.index('if (caNote.claim('))
            self.assertIn('nx_ca_note::remember(', mm)
            self.assertIn('nx_writer::reuse(nxWaitedFence, submittedFence', mm)
            self.assertNotIn('nxDeferredWriter', mm)
            for option in ('nx-writer=1', 'nx-store=1', 'nx_store_counts', 'presenter.pair(c)',
                           'nx-ub=1', 'kUbPublish', 'kUbCancel', 'nm_a740_compute_ubwc4_layout',
                           'UbOutcome::Unconfirmed', 'nx_ub_stage'):
                self.assertIn(option, lease)
            for text in ('0x4e580100u', 'validLease(', '_gpuFenceRetired', 'ticket ? 5u : 2u',
                         'nx_ca_note::deliver(', '"CAGetDebugOption"'):
                self.assertIn(text, lease)

    @unittest.skipUnless(WORK, 'Set NX769J_MAINLINE_WORK to the private signed build directory')
    def test_signed_pair_and_code_pages(self):
        work = Path(WORK)
        root = Path(os.environ.get('NX769J_BINDING_ROOT', work.parents[1] if TB else work.parent))
        base = root/'r245-metal-shadow'
        report = mainline.verify_pair(base, work/'build', work/'pair')
        self.assertEqual(report['entries'], 17)
        self.assertFalse(report['hardware_tested'])
        manifest = json.loads((work/'build/manifest.json').read_bytes())
        src = work/('final-source/source/NativeMetal' if TB else 'src/NativeMetal')
        self.assertEqual(manifest['mainline'], mainline.verify_source(src, mainline.pins()))
        files = {k: (work/'build/signed'/k).read_bytes() for k in carrier.FILES}
        if TB:
            workflow = (work/'tb/.github/workflows/ios27-metal-plugin.yml').read_bytes()
            self.assertEqual(mainline.digest(workflow), '67807ce523715998d520aa408fc8f882e69cd5cb3ea68ef8b373ee9331a03f20')
            for name, rev in TB_PINS.items():
                self.assertEqual(re.findall(r'repository: UniXNU/'+name+r'\s+ref: ([0-9a-f]{40})',
                                            workflow.decode()), [rev])
            shader = (work/'build/obj/ycbcr_convert.metallib').read_bytes()
            source = (src/'objc/NativeAdrenoMetalV2/ycbcr_convert.metal').read_bytes()
            self.assertEqual(mainline.digest(source), manifest['tb710fu_ycbcr']['source_sha256'])
            self.assertEqual(mainline.digest(shader), manifest['tb710fu_ycbcr']['metallib_sha256'])
            self.assertIn(b'nm_v2_ycbcr420_to_rgba', shader)
            self.assertEqual(files[carrier.PLUGIN].count(shader), 1)
            with self.assertRaisesRegex(ValueError, 'Missing TB710FU'):
                mainline.verify_build(dict(manifest, tb710fu_ycbcr=None), files)
        else:
            self.assertNotIn('tb710fu_ycbcr', manifest)
        binary = bytearray(files[carrier.PLUGIN])
        binary[16384] ^= 1
        files[carrier.PLUGIN] = bytes(binary)
        with self.assertRaisesRegex(ValueError, 'CodeDirectory page'):
            mainline.verify_build(manifest, files)


if __name__ == '__main__':
    unittest.main()
