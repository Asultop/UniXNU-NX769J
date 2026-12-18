"""Exercise the staged 24A446 UFS parser and NX769J adapter with no device."""
import hashlib
import os
from pathlib import Path
import runpy
import shutil
import struct
import subprocess
import tempfile
import unittest
import zlib

ROOT = Path(__file__).resolve().parents[1]
BUILDER = runpy.run_path(str(ROOT / 'scripts/build-nx769j-sheng-ufs.py'))
COMPILER = shutil.which('c++') or shutil.which('g++') or shutil.which('clang++')
SOURCE = os.environ.get('SHENG_UFS_SOURCE')
FIRST, LAST = 115613440, 124002047


def fixture(output, layout=False):
    command = [COMPILER, '-std=c++17', '-Wall', '-Wextra', '-Werror', '-I', str(ROOT / 'package/storage')]
    if layout:
        BUILDER['stage_source'](Path(SOURCE), output.parent)
        command.extend(['-DNX_UFS_LAYOUT', '-I', str(output.parent)])
    subprocess.run([*command, str(ROOT / 'package/tests/Nx769jUfsProbe.cpp'), '-o', str(output)], check=True)


def disk(label='unixnu', first=FIRST, last=LAST, duplicate=False, damage=None, offset=1048576):
    header, entries, manifest = (bytearray(4096) for _ in range(3))
    struct.pack_into('<8sIIIIQQQQ16xQII', header, 0, b'EFI PART', 0x10000, 92, 0, 0,
                     1, 124002303, 6, 124002298, 2, 32, 128)
    for i, (name, start, end) in enumerate([('unixnu' if duplicate else 'userdata', 3302184, FIRST-1),
                                           (label, first, last)]):
        struct.pack_into('<16s16xQQ8x72s', entries, i*128, b'partition', start, end, name.encode('utf-16le'))
    struct.pack_into('<I', header, 88, zlib.crc32(entries))
    struct.pack_into('<I', header, 16, zlib.crc32(header[:92]))
    struct.pack_into('<8sIIQ', manifest, 0, b'SHNGROOT', 2, 2, 4194304)
    struct.pack_into('<32sQQII', manifest, 24, b'OS', offset, 4096, 512, 1)
    struct.pack_into('<32sQQII', manifest, 152, b'OS.vroot', 2097152, 4096, 4096, 3)
    manifest[4064:] = hashlib.sha256(manifest[:4064]).digest()
    if damage is not None:
        (header, entries, manifest)[damage][60] ^= 1
    return header + entries + manifest + hashlib.sha256(manifest[:4064]).digest()


class LayoutRewriteTest(unittest.TestCase):
    @staticmethod
    def sample():
        return ('static const char wanted[] = "userdata";\n'
                'duplicate userdata partition\nno userdata partition\nuserdata first block read\n'
                'if (entriesLba < 2 || entriesLba > 64 || !count || count > 128) {\n'
                '  gRootDiagnostic.first = layout->userdataFirst;\n')

    def test_board_rewrites(self):
        text = BUILDER['rewrite_layout'](self.sample())
        self.assertIn('static const char wanted[] = "unixnu";', text)
        self.assertIn('duplicate unixnu partition', text)
        self.assertIn('no unixnu partition', text)
        self.assertIn('unixnu first block read', text)
        self.assertIn('entriesLba != 2 || count != 32', text)
        self.assertIn('layout->userdataFirst != 115613440ULL', text)
        self.assertIn('layout->userdataLast != 124002047ULL', text)
        self.assertIn('backup != 124002303ULL', text)
        self.assertNotIn('userdata"', text)
        self.assertNotIn('entriesLba > 64', text)
        self.assertTrue(text.rstrip().endswith('gRootDiagnostic.first = layout->userdataFirst;'))

    def test_rewrite_rejects_changed_input(self):
        cases = [
            ('Unrecognized ShengUfs GPT selector in RootLayout.h',
             self.sample().replace('static const char wanted[] = "userdata";', '')),
            ('Unrecognized ShengUfs GPT selector in RootLayout.h',
             self.sample() + 'static const char wanted[] = "userdata";\n'),
            ('Unrecognized ShengUfs GPT geometry check in RootLayout.h',
             self.sample().replace('entriesLba < 2 || entriesLba > 64 || !count || count > 128', '')),
            ('Unrecognized layout read boundary',
             self.sample().replace('  gRootDiagnostic.first = layout->userdataFirst;\n', '')),
        ]
        for message, text in cases:
            with self.subTest(message=message), self.assertRaisesRegex(ValueError, message):
                BUILDER['rewrite_layout'](text)


class AdapterStructureTest(unittest.TestCase):
    def read(self, name):
        return (ROOT / 'package' / name).read_text()

    def test_removed_shims_are_gone(self):
        for name in ('storage/Nx769jUfsProbe.cpp', 'storage/Nx769jVerifiedPages.h',
                     'storage/Nx769jReadQueue.h', 'storage/Nx769jReadWorker.h'):
            with self.subTest(name=name):
                self.assertFalse((ROOT / 'package' / name).exists())

    def test_media_uses_verified_driver(self):
        source = self.read('storage/Nx769jRootMedia.h')
        for key in ('native_ufs_source_create', 'native_source_root_policies_load',
                    '__GLOBAL__sub_I_NativeUfs.cpp', 'native_ufs_part_find', 'native_ufs_part_read',
                    'native_ufs_root_step', 'native_ufs_root_failure', 'native-ufs-root',
                    'nx769j-root', 'native_ram_block_sparse', 'NX769J RAM Data started bytes='):
            self.assertIn(key, source)
        for key in ('class NativeUfsBlock', 'NxUfsBlockCache', 'ufsReadWindow', 'NativeUfsBlock::prepare',
                    'NX769J_VERIFIED_ROOT'):
            self.assertNotIn(key, source)

    def test_binding_uses_verified_query(self):
        source = self.read('storage/Nx769jRootBinding.h')
        for key in ('native_ufs_block_authenticates', 'nxVerifiedVolumeQuery', 'nxSystemDevice',
                    'native_verified_block_root_authorized', 'native_verified_block_manifest_sha384',
                    'native_verified_block_volume_device'):
            self.assertIn(key, source)
        for key in ('nxBoundMedia', 'nxPublished', 'ufsMediaHasAncestor'):
            self.assertNotIn(key, source)

    def test_read_only_shim_is_lun4_grant(self):
        source = self.read('storage/Nx769jUfsReadOnly.h')
        for key in ('nxFirmwareRequest', 'nxUfsPermitted', 'Nx769jModemPolicy.h'):
            self.assertIn(key, source)
        for key in ('NxTableBatch', 'NxUfsBlockCache', 'NxUfsReuse', 'NxUfsWait', 'nxUfsReadRange'):
            self.assertNotIn(key, source)

    def test_root_policy_and_entry(self):
        policy = self.read('storage/Nx769jRootPolicy.h')
        for key in ('native_source_root_policies_load', 'verified_root_policy_count != 2',
                    'VR_HEADER_BYTES + VR_SIGNATURE_BYTES', 'vr_open_header', 'nxRootUuid[i]'):
            self.assertIn(key, policy)
        entry = self.read('storage/Nx769jSourceStorage.cpp')
        for key in ('boot_progress_poll', 'nx769j-ufs-ro', 'native_source_storage_start'):
            self.assertIn(key, entry)

    def test_builder_has_no_probe_path(self):
        source = (ROOT / 'scripts/build-nx769j-sheng-ufs.py').read_text()
        self.assertNotIn('def stage_probe', source)
        self.assertNotIn('def stage_layout', source)
        self.assertNotIn('NX769J_VERIFIED_ROOT', source)
        self.assertNotIn('stage_probe', BUILDER)
        self.assertIn('SHENGUFS_INPUTS', BUILDER)
        for name in ('NativeUfs.cpp', 'RootLayout.h', 'RootCommands.h', 'RootWindowRead.h'):
            self.assertIn(name, BUILDER['SHENGUFS_INPUTS'])


class VolatileRamTest(unittest.TestCase):
    def test_abi_excludes_store_and_loader_reclaim(self):
        symbols = {'_native_ram_block_' + name for name in
                   ('volume_seed', 'volume_device', 'bytes', 'sparse', 'gpu_addon')}
        check = BUILDER['check_ram_symbols']
        check(symbols, {'_IOMallocZero'})
        for missing in symbols:
            with self.subTest(missing=missing), self.assertRaisesRegex(ValueError, 'missing='):
                check(symbols - {missing}, {missing})
        for symbol in ('_native_ufs_store_write_cached', '_native_ufs_store_open',
                       '_ml_static_mfree_prepare', '_IODTFreeLoaderInfo'):
            with self.subTest(imported=symbol), self.assertRaisesRegex(ValueError, symbol):
                check(symbols, {symbol})
            with self.subTest(exported=symbol), self.assertRaisesRegex(ValueError, symbol):
                check(symbols | {symbol}, set())

    @unittest.skipUnless(os.environ.get('RAM_BLOCK_SOURCE'), 'Set RAM_BLOCK_SOURCE to the pinned RamBlock checkout')
    def test_staged_ram_is_sparse_only_and_checks_both_inputs(self):
        source = Path(os.environ['RAM_BLOCK_SOURCE'])
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            text = BUILDER['stage_ram'](source, work).read_text()
            for required in ('ramSparseImport(', 'ramSparseIO(', 'SHA256_Final(', 'logical > (2ULL << 30)',
                             'if (!packed || range)', 'native_ram_block_volume_device(',
                             'ownerMode ? "UFS" : kIOPropertyPhysicalInterconnectTypeVirtual',
                             'logical != nx_owner::Page * nx_owner::Blocks'):
                self.assertIn(required, text)
            for forbidden in ('native_ufs_store_', 'ml_static_mfree', 'IODTFreeLoaderInfo',
                              'attachStore(', 'PersistOverlay.h', 'DirectDisk.h'):
                self.assertNotIn(forbidden, text)
            changed = work / 'changed'
            changed.mkdir()
            for name in BUILDER['RAM_INPUTS']:
                for original in BUILDER['RAM_INPUTS']:
                    shutil.copyfile(source / original, changed / original)
                with (changed / name).open('a') as f:
                    f.write('// new revision')
                with self.subTest(name=name), self.assertRaisesRegex(ValueError, 'Review changed RamBlock ' + name):
                    BUILDER['stage_ram'](changed, work)


@unittest.skipUnless(COMPILER, 'C++17 compiler required')
class UfsTest(unittest.TestCase):
    def test_link_sampler(self):
        with tempfile.TemporaryDirectory() as directory:
            exe = Path(directory) / 'link.exe'
            fixture(exe)
            subprocess.run([exe], check=True)

    @unittest.skipUnless(SOURCE and os.environ.get('VERIFIED_ROOT_SOURCE'),
                         'Set SHENG_UFS_SOURCE and VERIFIED_ROOT_SOURCE to the selected sources')
    def test_authenticated_table_pages(self):
        kit = Path(os.environ['VERIFIED_ROOT_SOURCE']).resolve()
        # The Windows MinGW toolchain used for the board fixtures has no
        # OpenSSL development headers. Build and run both objects under WSL.
        if os.name == 'nt' and not shutil.which('cc') and shutil.which('wsl'):
            def linux(path):
                return subprocess.check_output(['wsl', '--exec', 'wslpath', '-a', str(path)],
                                               text=True, timeout=30).strip()
            subprocess.run(['wsl', '--exec', 'env', 'SHENG_UFS_SOURCE=' + linux(Path(SOURCE).resolve()),
                            'VERIFIED_ROOT_SOURCE=' + linux(kit), 'python3', '-B', linux(Path(__file__).resolve()),
                            'UfsTest.test_authenticated_table_pages'], check=True, timeout=120)
            return
        with tempfile.TemporaryDirectory() as directory:
            obj = Path(directory) / 'verified_root.o'
            exe = Path(directory) / 'pages'
            cc = shutil.which('cc') or shutil.which('gcc') or shutil.which('clang')
            self.assertIsNotNone(cc, 'A C compiler is required for verified_root.c')
            subprocess.run([cc, '-I', str(kit / 'include'), '-c', str(kit / 'src/verified_root.c'), '-o', str(obj)], check=True)
            subprocess.run([COMPILER, '-std=c++17', '-O2', '-Wall', '-Wextra', '-Werror', '-I', str(kit / 'include'),
                            str(Path(SOURCE) / 'tests/VerifiedTableCache.cpp'), str(obj),
                            '-lcrypto', '-pthread', '-o', str(exe)], check=True)
            subprocess.run([str(exe)], check=True, timeout=30)

    @unittest.skipUnless(SOURCE, 'Set SHENG_UFS_SOURCE to the selected ShengUfs checkout')
    def test_staged_source_and_layout(self):
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            exe = work / 'layout.exe'
            fixture(exe, True)
            staged_layout = (work / 'RootLayout.h').read_text()
            for key in ('static const char wanted[] = "unixnu";', 'entriesLba != 2 || count != 32',
                        '115613440ULL', '124002047ULL', '124002303ULL', 'gScratch[kDataMax]',
                        'static uint8_t *gScratch;', 'IOMallocData (kDataMax)',
                        'if (!rootScratchAlloc ()) {', '#ifdef NX_UFS_LAYOUT',
                        'unexpected unixnu geometry'):
                self.assertIn(key, staged_layout)
            for key in ('entriesLba > 64', 'wanted[] = "userdata"'):
                self.assertNotIn(key, staged_layout)
            for name in BUILDER['STAGED']:
                self.assertTrue((work / name).is_file(), name)
            native = (Path(SOURCE) / 'NativeUfs.cpp').read_text()
            self.assertEqual((work / 'NativeUfs.cpp').read_text(),
                             BUILDER['rewrite_scratch_native'](native))
            self.assertEqual((work / 'NativeUfs.cpp').read_text().count('rootScratchAlloc'), 2)
            for options, expected in [({}, '3 parsed 0 1 1'),
                                      ({'damage': 0}, '1 GPT header CRC/revision 0 0 0'),
                                      ({'damage': 1}, '2 GPT entries CRC 0 0 0'),
                                      ({'label': 'unixnu2'}, '2 no unixnu partition 0 0 0'),
                                      ({'duplicate': True}, '2 duplicate unixnu partition 0 0 0'),
                                      ({'first': FIRST-1}, '2 GPT partition overlap 0 0 0'),
                                      ({'last': LAST-1}, '2 unexpected unixnu geometry 0 0 0'),
                                      ({'last': LAST+256}, '2 GPT partition bounds 0 0 0'),
                                      ({'damage': 2}, '3 parsed 3 0 0'),
                                      ({'offset': 4194304}, '3 parsed 4 0 0'),
                                      ({'offset': 2097152}, '3 parsed 6 0 0')]:
                with self.subTest(options=options):
                    self.assertEqual(subprocess.check_output([exe], input=disk(**options)).decode().strip(), expected)

    def test_scratch_rewrites(self):
        layout = ('static uint8_t gScratch[kDataMax];\n'
                  'static bool findRootLayout (RootLayout *layout, const char **why)\n{\n'
                  '  gRootDiagnostic.stage = "GPT header";\n')
        rewritten = BUILDER['rewrite_scratch_layout'](layout)
        self.assertIn('static uint8_t *gScratch;', rewritten)
        self.assertIn('IOMallocData (kDataMax)', rewritten)
        self.assertIn('if (!rootScratchAlloc ()) {', rewritten)
        with self.assertRaisesRegex(ValueError, 'scratch buffer'):
            BUILDER['rewrite_scratch_layout']('')
        with self.assertRaisesRegex(ValueError, 'findRootLayout'):
            BUILDER['rewrite_scratch_layout']('static uint8_t gScratch[kDataMax];\n')
        native = ('static bool readPolicyTable (const char *window, uint8_t *table, uint64_t tableBytes)\n{\n'
                  '  uint64_t lba = 0;\n'
                  '  uint8_t digest[32];\n'
                  '  if (!hashPolicyTable (lba, hashBytes, gScratch, pageHashes, nullptr, digest)) return false;\n')
        self.assertEqual(BUILDER['rewrite_scratch_native'](native).count('rootScratchAlloc'), 2)
        with self.assertRaisesRegex(ValueError, 'readPolicyTable'):
            BUILDER['rewrite_scratch_native']('')
        with self.assertRaisesRegex(ValueError, 'policy table read'):
            BUILDER['rewrite_scratch_native']('static bool readPolicyTable (const char *window, uint8_t *table, uint64_t tableBytes)\n{\n')

    @unittest.skipUnless(SOURCE, 'Set SHENG_UFS_SOURCE to the selected ShengUfs checkout')
    def test_staging_rejects_changed_inputs(self):
        source = Path(SOURCE)
        with tempfile.TemporaryDirectory() as directory:
            changed = Path(directory) / 'changed'
            work = Path(directory) / 'work'
            changed.mkdir()
            work.mkdir()
            for name in BUILDER['SHENGUFS_INPUTS']:
                shutil.copyfile(source / name, changed / name)
            for name in BUILDER['SHENGUFS_INPUTS']:
                with (changed / name).open('a') as f:
                    f.write('// new revision')
                with self.subTest(name=name), self.assertRaisesRegex(ValueError, 'Review changed ShengUfs ' + name):
                    BUILDER['stage_source'](changed, work)
                shutil.copyfile(source / name, changed / name)


if __name__ == '__main__':
    unittest.main()
