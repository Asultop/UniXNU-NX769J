"""Exercise the staged 24A446 UFS parser and command gate with no device."""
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
    command = [COMPILER, '-std=c++17', '-Wall', '-Wextra', '-Werror', '-I', ROOT / 'package/storage']
    if layout:
        BUILDER['stage_probe'](Path(SOURCE), output.parent)
        command.extend(['-DNX_UFS_LAYOUT', '-I', output.parent])
    subprocess.run([*command, ROOT / 'package/tests/Nx769jUfsProbe.cpp', '-o', output], check=True)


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
                             'if (!packed || range)', 'native_ram_block_volume_device('):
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
    def test_command_gate(self):
        with tempfile.TemporaryDirectory() as directory:
            exe = Path(directory) / 'gate.exe'
            fixture(exe)
            subprocess.run([exe], check=True)

    @unittest.skipUnless(SOURCE, 'Set SHENG_UFS_SOURCE to the selected ShengUfs checkout')
    def test_staged_probe(self):
        with tempfile.TemporaryDirectory() as directory:
            exe = Path(directory) / 'layout.exe'
            fixture(exe, True)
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
            staged = Path(directory) / 'RootCommands.h'
            self.assertNotIn('static IOReturn hostWrite4k', staged.read_text())
            with self.assertRaisesRegex(ValueError, 'changed ShengUfs'):
                BUILDER['stage_probe'](Path(directory), Path(directory))


if __name__ == '__main__':
    unittest.main()
